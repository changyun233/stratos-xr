#include "Interface/Core/LookupCache.h"
#include <fstream>
#include <string>
#include <cstring>
#include <vector>
#include <atomic>
#include <thread>
#include <ctime>
#include <cstdio>
#include <cstdlib>

using Map = FEXCore::GuestToHostMap;
using Link = FEXCore::Context::ExitFunctionLinkData;
void require(bool ok) { if (!ok) std::abort(); }
void count(Link* p) { ++p->HostCode; }
struct Memory { uint64_t resident{}, size{}; };
Memory arena_memory() {
  Memory m;
  std::ifstream in("/proc/self/smaps");
  require(bool(in)); std::string line;
  bool selected=false;
  while(std::getline(in,line)) {
    unsigned long start,finish,n;
    if(std::sscanf(line.c_str(),"%lx-%lx",&start,&finish)==2) selected=line.find("[anon:FEXMem_BlockLinks]")!=std::string::npos;
    else if (selected && std::sscanf(line.c_str(),"Rss: %lu kB",&n)==1) m.resident+=n;
    else if (selected && std::sscanf(line.c_str(),"Size: %lu kB",&n)==1) m.size+=n;
  }
  return m;
}
uint64_t now() {
  timespec t{}; require(!clock_gettime(CLOCK_THREAD_CPUTIME_ID,&t));
  return uint64_t(t.tv_sec)*1000000000+t.tv_nsec;
}
void regression() {
  // Keep an independent map alive throughout the clear. Check both maps through the public locked API.
  Map a,b;
  Link links[5]{};
  uint64_t pages[]={0x1000,0x2000}, keys[]={0x1040,0x2080};
  {
    auto l=b.AcquireWriteLock(); b.AddBlockLink(keys[0],&links[4],count,l);
  }
  {
    auto l=a.AcquireWriteLock();
    a.AddBlockMapping(keys[0],pages,&links[0],l);
    require(a.AddBlockExecutableRange(std::span{keys},0x1000,8192,l));
    a.AddBlockLink(keys[0],&links[0],count,l);
    a.AddBlockLink(keys[0],&links[1],count,l);
    a.AddBlockLink(keys[0],&links[1],count,l);
    a.AddBlockLink(keys[1],&links[2],count,l);
    require(a.Erase(keys[0],l));
    require(links[0].HostCode==1 && links[1].HostCode==1 && links[2].HostCode==0);
    a.ClearCache(l);
    require(a.BlockList.empty() && a.BlockLinks->empty() && a.CodePages.size()==2);
    require(links[2].HostCode==0); // The original full clear does not call delinkers.
    a.ClearCache(l);
    a.AddBlockLink(keys[0],&links[3],count,l);
  }
  a.InvalidateRange(0x1000,8192);
  require(links[3].HostCode==1 && a.CodePages.empty());
  { auto l=b.AcquireWriteLock(); b.Erase(keys[0],l); }
  require(links[4].HostCode==1);
  std::atomic<bool> ready=false, done=false;
  std::thread reader([&]{
    while(!done.load(std::memory_order_relaxed)){
      auto l=a.AcquireReadLock();
      ready.store(true);
      if(const auto* e=a.FindBlock(keys[0],l)) require(e->HostCode==reinterpret_cast<uintptr_t>(&links[0]));
    }
  });
  while(!ready.load()) std::this_thread::yield();
  for(size_t i=0;i<2000;i++){
    auto l=a.AcquireWriteLock();
    a.AddBlockMapping(keys[0],pages,&links[0],l);
    a.AddBlockLink(keys[0],&links[0],count,l); a.ClearCache(l);
  }
  done.store(true); reader.join();
}
int main(int argc,char**argv){
  if(argc==1){regression();std::puts("ok");return 0;}
  if(argc==2 && std::string(argv[1])=="cadence") {
    std::puts("edges,rounds,cpu_ns_per_clear_and_fill,post_rss_kib");
    for(unsigned n: {0u,1u,4u,16u}) {
      constexpr unsigned loops=100000;
      Map a; Link record[16]{};
      auto start=now();
      for(unsigned i=0;i<loops;i++) {
        auto l=a.AcquireWriteLock();
        for(unsigned j=0;j<n;j++) a.AddBlockLink(j+1,&record[j],count,l);
        a.ClearCache(l);
      }
      double ns=double(now()-start)/loops;
      std::printf("%u,%u,%.1f,%lu\n",n,loops,ns,arena_memory().resident);
    }
    return 0;
  }
  if(argc!=4) return 2;
  const unsigned rounds=std::strtoul(argv[1],nullptr,10), edges=std::strtoul(argv[2],nullptr,10);
  const bool clear=std::string(argv[3])=="clear"; if(!clear && std::string(argv[3])!="erase") return 2;
  if(!rounds || rounds>1000 || !edges || edges>500000) return 2;
  // The thunks and test addresses belong only to this fixture; callbacks update a counter, never executable memory.
  std::vector<Link> records(edges);
  std::puts("round,arena_pre_rss_kib,arena_pre_size_kib,arena_post_rss_kib,arena_post_size_kib,fill_cpu_ns,reset_cpu_ns");
  {
    Map a;
    for(unsigned i=0;i<rounds;i++){
      auto t=now();
      {
        auto l=a.AcquireWriteLock();
        for(unsigned n=0;n<edges;n++) a.AddBlockLink(1+n/4,&records[n],count,l);
      }
      auto t2=now(); const auto pre=arena_memory(); t= t2-t;
      auto t3=now();
      {
        auto l=a.AcquireWriteLock();
        require(a.BlockLinks->size()==edges);
        if(clear) a.ClearCache(l);
        else for(unsigned n=0;n<edges;n+=4) a.Erase(1+n/4,l);
        require(a.BlockLinks->empty());
      }
      auto delta=now()-t3; const auto post=arena_memory();
      require(pre.resident!=0);
      std::printf("%u,%lu,%lu,%lu,%lu,%lu,%lu\n",i+1,pre.resident,pre.size,post.resident,post.size,t,delta);
    }
  }
  for(auto& r:records) require(r.HostCode==(clear?0:rounds));
  require(!arena_memory().size);
}
