// Ring buffer against a mutex queue: throughput and round-trip latency, with repeats.
#include <pthread.h>
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <mutex>
#include <thread>
#include <vector>
#include "market.hpp"
#include "spsc.hpp"
using namespace risk;

struct MutexQueue {
    std::deque<uint64_t> q;
    std::mutex m;
    bool push(uint64_t v) { std::lock_guard<std::mutex> l(m); if (q.size() == 1024) return false; q.push_back(v); return true; }
    bool pop(uint64_t& v) { std::lock_guard<std::mutex> l(m); if (q.empty()) return false; v = q.front(); q.pop_front(); return true; }
};

static void pin(int cpu) {
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);
    if (pthread_setaffinity_np(pthread_self(), sizeof set, &set)) fprintf(stderr, "cannot pin to cpu %d\n", cpu);
}
template <class F> void wait_for(F ready) { while (!ready()) std::this_thread::yield(); }

template <class Q> double throughput(uint64_t n, int a, int b) {
    static Q q;
    std::thread p([&] { pin(a); for (uint64_t i = 0; i < n; ++i) wait_for([&] { return q.push(i); }); });
    pin(b);
    const int64_t start = now_ns();
    uint64_t v = 0;
    for (uint64_t i = 0; i < n; ++i) {
        wait_for([&] { return q.pop(v); });
        if (v != i) { printf("WRONG VALUE\n"); exit(1); }
    }
    const int64_t end = now_ns();
    p.join();
    return n * 1e3 / (end - start);
}

template <class Q> std::vector<int64_t> round_trips(int n, int a, int b) {
    static Q out, back;
    std::thread echo([&] {
        pin(a);
        uint64_t v = 0;
        for (int i = 0; i < n; ++i) { wait_for([&] { return out.pop(v); }); wait_for([&] { return back.push(v); }); }
    });
    pin(b);
    std::vector<int64_t> t;
    t.reserve(n);
    uint64_t v = 0;
    for (int i = 0; i < n; ++i) {
        const int64_t start = now_ns();
        wait_for([&] { return out.push(i); });
        wait_for([&] { return back.pop(v); });
        t.push_back(now_ns() - start);
        if (v != static_cast<uint64_t>(i)) { printf("WRONG VALUE\n"); exit(1); }
    }
    echo.join();
    std::sort(t.begin(), t.end());
    return t;
}

template <class Q> void run(const char* name, int a, int b) {
    throughput<Q>(200000, a, b);                            // warm-up
    std::vector<double> rate;
    for (int i = 0; i < 7; ++i) rate.push_back(throughput<Q>(2000000, a, b));
    std::sort(rate.begin(), rate.end());
    const auto t = round_trips<Q>(200000, a, b);
    printf("%-6s median %.1f M msg/s (min %.1f, max %.1f)  round trip p50 %lld ns, p99 %lld, p99.9 %lld\n",
           name, rate[3], rate[0], rate[6], (long long)t[t.size() / 2], (long long)t[t.size() * 99 / 100],
           (long long)t[t.size() * 999 / 1000]);
}

int main(int argc, char** argv) {
    const int a = argc > 1 ? atoi(argv[1]) : 0, b = argc > 2 ? atoi(argv[2]) : 1;
    run<SpscQueue<uint64_t, 1024>>("spsc", a, b);
    run<MutexQueue>("mutex", a, b);
}
