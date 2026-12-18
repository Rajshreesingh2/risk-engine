// Phase 4: single-producer, single-consumer ring buffer.
#pragma once
#include <array>
#include <atomic>
#include <cstddef>

namespace risk {

template <class T, size_t N> class SpscQueue {
    static_assert((N & (N - 1)) == 0, "N must be a power of two");
    std::array<T, N> data_{};
    alignas(64) std::atomic<size_t> head_{0};   // written by the consumer only
    alignas(64) std::atomic<size_t> tail_{0};   // written by the producer only
public:
    bool push(const T& v) {
        const size_t t = tail_.load(std::memory_order_relaxed);
        if (t - head_.load(std::memory_order_acquire) == N) return false;     // full
        data_[t & (N - 1)] = v;
        tail_.store(t + 1, std::memory_order_release);                        // publish the slot
        return true;
    }
    // Entries waiting right now. A snapshot from any thread: the two counters are read separately, so it can be a
    // little stale, but it never exceeds N (head is read first, and head never passes tail).
    size_t depth() const {
        const size_t h = head_.load(std::memory_order_acquire), t = tail_.load(std::memory_order_acquire);
        return t - h > N ? N : t - h;
    }
    static constexpr size_t capacity() { return N; }
    bool pop(T& v) {
        const size_t h = head_.load(std::memory_order_relaxed);
        if (h == tail_.load(std::memory_order_acquire)) return false;         // empty
        v = data_[h & (N - 1)];
        head_.store(h + 1, std::memory_order_release);                        // free the slot
        return true;
    }
};

}  // namespace risk
