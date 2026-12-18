// Separate process: watches the engine and notices if it stops updating.
#include <cstdio>
#include <thread>
#include "market.hpp"
#include "net.hpp"
#include "shm.hpp"
using namespace risk;

int main(int argc, char** argv) {
    check_flags(argc, argv, {"--seconds", "--shm-name"});
    const std::string shm_name = arg(argc, argv, "--shm-name", "/risk_engine");
    if (!valid_shm_name(shm_name)) { fprintf(stderr, "--shm-name must look like /name\n"); return 1; }
    const double seconds = num_in(argc, argv, "--seconds", 3600, 0.5, 604800);
    const SeqSlot* slot = nullptr;
    RiskState r;
    for (int i = 0; i < seconds * 2; ++i) {
        if (!slot) slot = open_reader(shm_name.c_str());
        bool got = false;
        for (int tries = 0; slot && !got && tries < 1000; ++tries) got = slot->read(r);
        if (!got) puts("waiting for engine");
        else if (now_ns() - r.calc_ns > 500'000'000) puts("ENGINE DOWN: no heartbeat");
        else printf("market=%llu priced=%llu value=%.4f delta=%.4f gamma=%.4f %s\n",
                    (unsigned long long)r.market_version, (unsigned long long)r.pricing_version,
                    r.price, r.delta, r.gamma, r.reliable ? "OK" : "UNRELIABLE");
        fflush(stdout);
        std::this_thread::sleep_for(std::chrono::milliseconds(500));
    }
}
