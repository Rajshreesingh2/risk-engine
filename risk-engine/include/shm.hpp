// Publishes risk to other processes through shared memory, using a seqlock.
//
// Why a reader cannot accept a mixed snapshot:
//   The writer makes seq odd, stores each word with release, then makes seq even with release.
//   The reader loads seq (acquire), each word (acquire), then seq again.
//   If any word came from a newer write, that acquire load synchronises with the release store,
//   so the writer's earlier "seq is odd" store happens-before the second seq load. That load
//   must then see a newer value, and the snapshot is rejected.
// Assumptions: exactly one writer process (enforced by a file lock), lock-free 64-bit atomics,
// and writer and readers built from the same RiskState layout (checked by kLayout).
#pragma once
#include <string>
#include <cctype>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <new>
#include "book.hpp"

namespace risk {

class SeqSlot {
    static constexpr size_t kWords = (sizeof(RiskState) + 7) / 8;
    std::atomic<uint64_t> seq_{0};
    std::atomic<uint64_t> word_[kWords]{};
public:
    void write(const RiskState& r) {
        uint64_t w[kWords] = {};
        std::memcpy(w, &r, sizeof r);
        const uint64_t s = seq_.load(std::memory_order_relaxed) | 1;        // odd = writing
        seq_.store(s, std::memory_order_relaxed);
        for (size_t i = 0; i < kWords; ++i) word_[i].store(w[i], std::memory_order_release);
        seq_.store(s + 1, std::memory_order_release);
    }
    bool read(RiskState& r) const {
        const uint64_t before = seq_.load(std::memory_order_acquire);
        if (before & 1 || before == 0) return false;
        uint64_t w[kWords];
        for (size_t i = 0; i < kWords; ++i) w[i] = word_[i].load(std::memory_order_acquire);
        if (seq_.load(std::memory_order_relaxed) != before) return false;   // torn: try again
        std::memcpy(&r, w, sizeof r);
        return true;
    }
};
static_assert(std::atomic<uint64_t>::is_always_lock_free);

constexpr uint64_t kLayout = (uint64_t{0x5249534B} << 32) | sizeof(RiskState);

struct Region {
    std::atomic<uint64_t> layout;
    SeqSlot slot;
};

// Platform contract: Linux, a lock-free 64-bit atomic that works across processes (checked above),
// and POSIX shared memory, which starts zero-filled.
//
// Initialisation protocol (writer):
//   1. Open or create the object and take an exclusive flock. It is held until the process exits,
//      so there is one writer, and a crashed writer's lock is released by the kernel.
//   2. Fresh object (too small, or layout word still 0): size it, construct the Region, and only
//      then store the layout word with release. Readers accept a region only after they see it.
//   3. Same layout: keep the sequence number, so a reader never sees it go backwards.
//   4. Different layout: unlink the name and create a new object. Readers of the old layout keep
//      their own mapping of the old object, which nobody writes to again. Nothing is re-initialised
//      under a live reader.
// Reader: opens read-only, accepts nothing until the layout word matches, retries on torn reads.
// A writer that dies mid-write leaves the sequence odd, so readers get nothing until a new writer
// starts; the monitor then reports a stale timestamp.
// A POSIX shared-memory name: one leading slash, then letters, digits, '_', '.' or '-'. Instances on one host use different names.
inline bool valid_shm_name(const std::string& n) {
    if (n.size() < 2 || n.size() > 200 || n[0] != '/') return false;
    for (size_t i = 1; i < n.size(); ++i) {
        const char c = n[i];
        if (!(isalnum(static_cast<unsigned char>(c)) || c == '_' || c == '.' || c == '-')) return false;
    }
    return true;
}

inline SeqSlot* open_writer(const char* name) {
    for (int attempt = 0; attempt < 2; ++attempt) {
        const int fd = shm_open(name, O_CREAT | O_RDWR, 0600);
        if (fd < 0) return nullptr;
        struct stat st{};
        if (flock(fd, LOCK_EX | LOCK_NB) != 0 || fstat(fd, &st) != 0) { close(fd); return nullptr; }
        const bool fresh = st.st_size < static_cast<off_t>(sizeof(Region));
        if (fresh && ftruncate(fd, sizeof(Region)) != 0) { close(fd); return nullptr; }
        void* p = mmap(nullptr, sizeof(Region), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        if (p == MAP_FAILED) { close(fd); return nullptr; }
        auto* r = static_cast<Region*>(p);
        const uint64_t layout = fresh ? 0 : r->layout.load(std::memory_order_acquire);
        if (layout == kLayout) return &r->slot;                   // fd stays open to hold the lock
        if (layout == 0) {                                        // fresh, or a writer died before step 2
            new (p) Region();
            r->layout.store(kLayout, std::memory_order_release);
            return &r->slot;
        }
        munmap(p, sizeof(Region));                                // incompatible: replace the object
        shm_unlink(name);
        close(fd);
    }
    return nullptr;
}

// Reader: returns nullptr until a compatible writer has created the region.
inline const SeqSlot* open_reader(const char* name) {
    const int fd = shm_open(name, O_RDONLY, 0);
    if (fd < 0) return nullptr;
    struct stat st{};
    if (fstat(fd, &st) != 0 || st.st_size < static_cast<off_t>(sizeof(Region))) { close(fd); return nullptr; }
    void* p = mmap(nullptr, sizeof(Region), PROT_READ, MAP_SHARED, fd, 0);
    close(fd);
    if (p == MAP_FAILED) return nullptr;
    const auto* r = static_cast<const Region*>(p);
    if (r->layout.load(std::memory_order_acquire) != kLayout) { munmap(p, sizeof(Region)); return nullptr; }
    return &r->slot;
}

}  // namespace risk
