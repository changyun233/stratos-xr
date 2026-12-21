/* Host test for the patched Wine source. Run tests/test-window-media.sh.
 * Only the shutdown and event paths execute. MF services and locks are simulated. */
#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include "dlls/mfmediaengine/main.c"

const GUID GUID_NULL = {0};
const GUID MF_EVENT_TOPOLOGY_STATUS = {0};
static pthread_mutex_t engine_mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t session_mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_barrier_t lock_held, caller_returned;
static struct media_engine engine;
static IMFAsyncCallback *queued;
static IUnknown *queued_state;
static int shutdown_calls, release_calls, source_calls, event_releases, callbacks, queue_error;

void WINAPI EnterCriticalSection(CRITICAL_SECTION *cs)
{
    assert(cs == &engine.cs);
    assert(!pthread_mutex_lock(&engine_mutex));
}

void WINAPI LeaveCriticalSection(CRITICAL_SECTION *cs)
{
    assert(cs == &engine.cs);
    assert(!pthread_mutex_unlock(&engine_mutex));
}

/* Fail on unexpected work, including delivery of a stale session event. */
ULONG video_frame_sink_release(struct video_frame_sink *sink) { abort(); }
HRESULT video_frame_sink_query_iface(struct video_frame_sink *sink, REFIID riid, void **obj) { abort(); }
void video_frame_sink_notify_end_of_presentation_segment(struct video_frame_sink *sink) { abort(); }
HRESULT WINAPI MFGetService(IUnknown *object, REFGUID service, REFIID iid, void **obj) { abort(); }
HRESULT WINAPI PropVariantClear(PROPVARIANT *v) { abort(); }

static HRESULT WINAPI source_shutdown(IMFMediaSource *source)
{
    assert(!pthread_mutex_trylock(&engine_mutex));
    pthread_mutex_unlock(&engine_mutex);
    assert(engine.flags & FLAGS_ENGINE_SHUT_DOWN);
    ++source_calls;
    return S_OK;
}
static ULONG WINAPI source_release(IMFMediaSource *source) { return ++release_calls; }
static IMFMediaSourceVtbl svt = { .Shutdown = source_shutdown, .Release = source_release };
static IMFMediaSource source = { &svt };

static HRESULT WINAPI session_shutdown(IMFMediaSession *session)
{
    assert(!pthread_mutex_lock(&session_mutex));
    ++shutdown_calls;
    pthread_mutex_unlock(&session_mutex);
    return S_OK;
}
static ULONG WINAPI release_event(IMFMediaEvent *event) { return ++event_releases; }
static IMFMediaEventVtbl evt = { .Release = release_event };
static IMFMediaEvent event = { &evt };
static HRESULT WINAPI end_event(IMFMediaSession *session, IMFAsyncResult *result, IMFMediaEvent **out)
{
    *out = &event;
    return S_OK;
}
static IMFMediaSessionVtbl mvt = { .Shutdown = session_shutdown, .EndGetEvent = end_event };
static IMFMediaSession session = { &mvt };

static IUnknown *WINAPI state(IMFAsyncResult *result) { return queued_state; }
static HRESULT WINAPI status(IMFAsyncResult *result) { return MF_MEDIA_ENGINE_EVENT_FIRSTFRAMEREADY; }
static IMFAsyncResultVtbl rvt = { .GetStateNoAddRef = state, .GetStatus = status };
static IMFAsyncResult async_result = { &rvt };
static HRESULT WINAPI notify(IMFMediaEngineNotify *iface, DWORD type, DWORD_PTR p1, DWORD p2)
{
    ++callbacks;
    return S_OK;
}
static IMFMediaEngineNotifyVtbl nvt = { .EventNotify = notify };
static IMFMediaEngineNotify notice = { &nvt };

HRESULT WINAPI MFPutWorkItem(DWORD queue, IMFAsyncCallback *callback, IUnknown *state)
{
    assert(queue == MFASYNC_CALLBACK_QUEUE_STANDARD);
    assert(callback == &engine.session_events && state == (IUnknown *)&session);
    assert(!queued);
    if (queue_error) return E_FAIL;
    queued = callback;
    queued_state = state;
    return S_OK;
}

/* The worker cannot drop the session lock until the simulated application
 * continues. Synchronous session shutdown would block both threads. */
static void *worker(void *unused)
{
    pthread_mutex_lock(&session_mutex);
    pthread_barrier_wait(&lock_held);
    pthread_barrier_wait(&caller_returned);
    pthread_mutex_unlock(&session_mutex);
    assert(queued);
    assert(media_engine_session_events_Invoke(queued, &async_result) == S_OK);
    return NULL;
}

static void run_case(int active, int fail)
{
    pthread_t thread;
    const int use_worker = active && !fail;
    queue_error = fail;
    engine = (struct media_engine){ .session = &session, .callback = &notice };
    if (active) engine.presentation.source = &source;
    queued = NULL;
    queued_state = NULL;
    shutdown_calls = release_calls = source_calls = event_releases = callbacks = 0;
    assert(S_OK == media_engine_sink_events_Invoke(&engine.sink_events, &async_result));
    assert(callbacks == 1);
    if (use_worker) {
        assert(!pthread_create(&thread, NULL, worker, NULL));
        pthread_barrier_wait(&lock_held);
    }
    assert(S_OK == media_engine_Shutdown(&engine.IMFMediaEngineEx_iface));
    assert(shutdown_calls == !use_worker);
    assert(!!queued == use_worker);
    assert(source_calls == active && release_calls == active);
    assert(MF_E_SHUTDOWN == media_engine_Shutdown(&engine.IMFMediaEngineEx_iface));
    if (use_worker) {
        pthread_barrier_wait(&caller_returned);
        assert(!pthread_join(thread, NULL));
    }
    assert(shutdown_calls == 1);
    queued_state = NULL;
    assert(S_OK == media_engine_sink_events_Invoke(&engine.sink_events, &async_result));
    assert(S_OK == media_engine_session_events_Invoke(&engine.session_events, &async_result));
    assert(event_releases == 1 && callbacks == 1 && shutdown_calls == 1);
}

int main(void)
{
    assert(!pthread_barrier_init(&lock_held, NULL, 2));
    assert(!pthread_barrier_init(&caller_returned, NULL, 2));
    for (int i = 0; i < 1000; ++i) {
        run_case(1, 0);
        run_case(1, 1);
        run_case(0, 0);
    }
    pthread_barrier_destroy(&lock_held);
    pthread_barrier_destroy(&caller_returned);
    puts("PASS 1,000 contested sessions, 1,000 submission failures, 1,000 empty sessions, "
         "duplicate teardown and stale events");
    return 0;
}
