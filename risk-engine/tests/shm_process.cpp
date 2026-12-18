// Writer and readers in separate processes: single-writer lock, torn reads, writer crash and restart.
#include <signal.h>
#include <cstdio>
#include <sys/wait.h>
#include <unistd.h>
#include "market.hpp"
#include "shm.hpp"
using namespace risk;

static const char* kName = "/risk_engine_test";

static int fail(const char* why) { printf("FAIL: %s\n", why); shm_unlink(kName); return 1; }

static int count_bad(int expected_children) {
    int bad = 0, status = 0, seen = 0;
    while (wait(&status) > 0) { ++seen; bad += !(WIFEXITED(status) && WEXITSTATUS(status) == 0); }
    return bad + (seen != expected_children);
}

int main() {
    shm_unlink(kName);
    if (open_reader(kName)) return fail("reader before writer");
    SeqSlot* slot = open_writer(kName);
    if (!slot) return fail("open writer");
    if (open_writer(kName)) return fail("second writer was allowed");
    slot->write(RiskState{});

    // 1. Three reader processes against one writer: never torn, never backwards.
    for (int child = 0; child < 3; ++child)
        if (fork() == 0) {
            const SeqSlot* in = open_reader(kName);
            if (!in) _exit(2);
            RiskState r;
            double last = 0;
            while (last < 300000) {
                if (!in->read(r)) continue;
                if (r.price != r.delta || r.price != r.gamma || r.price < last) _exit(1);
                last = r.price;
            }
            _exit(0);
        }
    for (int i = 1; i <= 300000; ++i) {
        RiskState w;
        w.price = w.delta = w.gamma = i;
        slot->write(w);
    }
    if (count_bad(3)) return fail("torn or backwards read");
    shm_unlink(kName);

    // 2. The writer is killed (possibly mid-write) while readers are alive, then a new one starts.
    //    Readers must never see a torn value and must end up seeing the new writer's data.
    const pid_t first = fork();
    if (first == 0) {
        SeqSlot* s = open_writer(kName);
        if (!s) _exit(2);
        for (double i = 1;; ++i) { RiskState w; w.price = w.delta = w.gamma = 1e6 + i; s->write(w); }
    }
    usleep(300000);
    for (int child = 0; child < 2; ++child)
        if (fork() == 0) {
            const SeqSlot* in = nullptr;
            const int64_t end = now_ns() + 1'500'000'000;
            bool saw_second = false;
            RiskState r;
            while (now_ns() < end) {
                if (!in && !(in = open_reader(kName))) continue;
                if (!in->read(r)) continue;
                if (r.price != r.delta || r.price != r.gamma) _exit(1);
                saw_second |= r.price >= 2e6;
            }
            _exit(saw_second ? 0 : 3);
        }
    usleep(300000);
    kill(first, SIGKILL);
    waitpid(first, nullptr, 0);
    usleep(100000);
    if (fork() == 0) {                                            // the restarted writer
        SeqSlot* s = open_writer(kName);
        if (!s) _exit(2);
        const int64_t end = now_ns() + 700'000'000;
        for (double i = 1; now_ns() < end; ++i) { RiskState w; w.price = w.delta = w.gamma = 2e6 + i; s->write(w); }
        _exit(0);
    }
    if (count_bad(3)) return fail("reader saw a torn value, or never saw the restarted writer");
    shm_unlink(kName);

    // 3. A region with a different layout is replaced; a reader of the old region is left alone.
    {
        const int fd = shm_open(kName, O_CREAT | O_RDWR, 0600);
        if (fd < 0 || ftruncate(fd, sizeof(Region)) != 0) return fail("setup");
        void* p = mmap(nullptr, sizeof(Region), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        static_cast<Region*>(p)->layout.store(12345, std::memory_order_release);   // some older layout
        if (open_reader(kName)) return fail("reader accepted an incompatible layout");
        SeqSlot* s = open_writer(kName);
        if (!s) return fail("writer could not replace an incompatible region");
        RiskState w;
        w.price = 7;
        s->write(w);
        const SeqSlot* in = open_reader(kName);
        RiskState r;
        if (!in || !in->read(r) || r.price != 7) return fail("new region not readable");
        if (static_cast<Region*>(p)->layout.load() != 12345) return fail("old mapping was modified");
        close(fd);
    }
    shm_unlink(kName);
    puts("shared memory test passed");
    return 0;
}
