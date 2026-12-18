// Small helpers shared by the simulator and the engine.
#pragma once
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include <string>

inline std::string arg(int argc, char** argv, const char* name, const char* def) {
    for (int i = 1; i + 1 < argc; ++i)
        if (!strcmp(argv[i], name)) return argv[i + 1];
    return def;
}
inline bool parse_double(const std::string& s, double& out) {
    char* end = nullptr;
    out = strtod(s.c_str(), &end);
    return !s.empty() && *end == 0 && std::isfinite(out);
}
inline double num(int argc, char** argv, const char* name, double def) {
    const std::string s = arg(argc, argv, name, "");
    double v = def;
    if (!s.empty() && !parse_double(s, v)) { fprintf(stderr, "%s needs a number, got '%s'\n", name, s.c_str()); exit(1); }
    return v;
}
// Every option must be known, have a value, and be inside its range, or the program refuses to start.
inline void check_flags(int argc, char** argv, std::initializer_list<const char*> known) {
    for (int i = 1; i < argc; i += 2) {
        bool ok = false;
        for (const char* k : known) ok = ok || !strcmp(argv[i], k);
        if (!ok) { fprintf(stderr, "unknown option '%s'\n", argv[i]); exit(1); }
        if (i + 1 >= argc) { fprintf(stderr, "%s needs a value\n", argv[i]); exit(1); }
    }
}
inline double num_in(int argc, char** argv, const char* name, double def, double lo, double hi,
                     bool integer = false) {
    const double v = num(argc, argv, name, def);
    if (v < lo || v > hi || (integer && v != std::floor(v))) {
        fprintf(stderr, "%s must be %sbetween %g and %g, got %g\n", name, integer ? "a whole number " : "", lo, hi, v);
        exit(1);
    }
    return v;
}
inline std::string ipv4(int argc, char** argv, const char* name, const char* def, bool multicast) {
    const std::string s = arg(argc, argv, name, def);
    in_addr a{};
    if (inet_pton(AF_INET, s.c_str(), &a) != 1 || (multicast && (ntohl(a.s_addr) >> 28) != 0xE)) {
        fprintf(stderr, "%s must be %s, got '%s'\n", name, multicast ? "an IPv4 multicast address (224.0.0.0 to 239.255.255.255)" : "an IPv4 address", s.c_str());
        exit(1);
    }
    return s;
}
inline void must(bool ok, const char* what) {
    if (!ok) { perror(what); exit(1); }
}
