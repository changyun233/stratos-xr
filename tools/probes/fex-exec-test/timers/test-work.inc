static void checkWorkCounters() {
  using Work = GuestToHostMap::ExecPageWork;
  Work Counts {};
  size_t Result {};

  Generation Code;
  Code.add(First, {2 * Page, 3 * Page});
  Code.add(Second, {6 * Page});
  Code.add(Retained, {9 * Page});
  Code.link(First, Code.record(First, 128));
  Code.link(First, Code.record(First, 176));
  Code.link(Retained, Code.record(Retained, 224));
  Delinked.clear();
  const auto Lock = Code.Map.AcquireWriteLock();
  expect(Code.Map.InvalidateExecPages(Changes, Lock, Code.start(), Code.end(), &Result, &Counts),
         "counted transaction succeeds");
  expect(Result == 0 && Counts.BlocksValidated == 3 && Counts.BlocksClassified == 3 &&
           Counts.LinksValidated == 3 && Counts.LinksDelinked == 2 && Counts.KeysErased == 2 &&
           Delinked.size() == 2,
         "each entry pass is counted and erases differ from the count of delinks");
  expect(Code.Map.InvalidateExecPages(Changes, Lock, Code.start(), Code.end(), &Result, &Counts) &&
           Counts.BlocksValidated == 1 && Counts.BlocksClassified == 1 && Counts.LinksValidated == 1 &&
           Counts.LinksDelinked == 0 && Counts.KeysErased == 0,
         "repeated call recounts surviving entries and erases none");

  Generation BadLink;
  BadLink.add(First, {2 * Page, 3 * Page});
  BadLink.add(Second, {6 * Page});
  BadLink.link(First, BadLink.record(First, 128));
  BadLink.link(Second, BadLink.record(Second, 176, std::numeric_limits<int64_t>::max()));
  Delinked.clear();
  const auto BadLinkLock = BadLink.Map.AcquireWriteLock();
  expect(!BadLink.Map.InvalidateExecPages(Changes, BadLinkLock, BadLink.start(), BadLink.end(), &Result, &Counts),
         "later invalid link falls back");
  expect(Result == 3 && Counts.BlocksValidated == 0 && Counts.BlocksClassified == 0 &&
           Counts.LinksValidated == 2 && Counts.LinksDelinked == 0 && Counts.KeysErased == 0 && Delinked.empty(),
         "rejected link counts work actually visited and leaves the map intact");

  Generation BadBlock;
  BadBlock.add(First, {2 * Page, 3 * Page});
  BadBlock.add(Second, {6 * Page}, BadBlock.end());
  BadBlock.add(Retained, {9 * Page});
  BadBlock.link(First, BadBlock.record(First));
  const auto BadBlockLock = BadBlock.Map.AcquireWriteLock();
  expect(!BadBlock.Map.InvalidateExecPages(Changes, BadBlockLock, BadBlock.start(), BadBlock.end(), &Result, &Counts),
         "later invalid block falls back");
  expect(Result == 4 && Counts.BlocksValidated == 2 && Counts.BlocksClassified == 0 &&
           Counts.LinksValidated == 1 && Counts.LinksDelinked == 0 && Counts.KeysErased == 0,
         "block fallback counts incomplete verification");
  expect(!BadBlock.Map.InvalidateExecPages({}, BadBlockLock, BadBlock.start(), BadBlock.end(), &Result, &Counts) &&
           Result == 1 && Counts.BlocksValidated == 0 && Counts.BlocksClassified == 0 && Counts.LinksValidated == 0 &&
           Counts.LinksDelinked == 0 && Counts.KeysErased == 0,
         "bounds rejection before scan reports zero work");
}
