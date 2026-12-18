// Peak-memory model against reality, in a fresh process (the kernel's high-water mark only ever rises, so an earlier
// test's peak would hide a under-estimate). Worst case for train(): every training path in the money, one bucket.
//   mem_worst            runs normal equations and QR in turn, each in its own child process
#include <sys/wait.h>
#include <unistd.h>
#include <cstdio>
#include <cstdlib>
#include "pricer.hpp"
using namespace risk;

static long peak_bytes() {
    long v = 0;
    if (FILE* f = fopen("/proc/self/status", "r")) {
        char line[256];
        while (fgets(line, sizeof line, f)) if (sscanf(line, "VmHWM: %ld kB", &v) == 1) break;
        fclose(f);
    }
    return v * 1024;
}

static int run(bool qr, int threads) {
    Contract c;
    Market m;
    McConfig k;
    k.train_paths = 400000; k.price_paths = 100000; k.threads = threads; k.qr = qr; k.buckets = 1;
    const std::vector<Position> book = {{1000, 1}, {1000, 2}};              // strike far above spot: every path in the money
    const long before = peak_bytes();
    mc_book(c, m, k, book);
    const long grew = peak_bytes() - before;
    const MemoryPlan p = plan_memory(c, k, book.size());
    const double ratio = double(grew) / double(p.counted);
    printf("%-6s %d thread(s): itemised %ld MiB, measured growth %ld MiB (%.3f of itemised), budgeted total %ld MiB\n",
           qr ? "QR" : "normal", threads, long(p.counted >> 20), grew >> 20, ratio, long(p.total >> 20));
    // The itemised count must be right to within a few percent, and the budget must cover the measurement.
    const bool ok = before > 0 && ratio > 0.9 && ratio < 1.05 && grew <= static_cast<long>(p.total);
    if (!ok) printf("FAIL: memory model off\n");
    return ok ? 0 : 1;
}

int main() {
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_THREAD__)
    std::puts("skipped: peak RSS is not comparable under a sanitizer");
    return 0;
#endif
    int bad = 0;
    for (bool qr : {false, true})
        for (int threads : {1, 2}) {
            fflush(stdout);
            const pid_t pid = fork();
            if (pid == 0) _exit(run(qr, threads));
            int status = 0;
            waitpid(pid, &status, 0);
            bad |= !(WIFEXITED(status) && WEXITSTATUS(status) == 0);
        }
    printf(bad ? "memory model test FAILED\n" : "memory model test passed\n");
    return bad;
}
