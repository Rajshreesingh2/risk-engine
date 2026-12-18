// Minimal JSON writer for the engine's telemetry and the pricing jobs. Output only; the C++ side never parses JSON.
#pragma once
#include <cmath>
#include <cstdio>
#include <string>
#include <vector>

namespace risk {

class Json {
    std::string out_;
    std::vector<bool> first_;
    bool after_key_ = false;
    void prefix() {
        if (after_key_) { after_key_ = false; return; }
        if (!first_.empty()) { if (!first_.back()) out_ += ','; first_.back() = false; }
    }
    void quoted(const std::string& s) {
        out_ += '"';
        for (unsigned char ch : s) {
            if (ch == '"' || ch == '\\') { out_ += '\\'; out_ += static_cast<char>(ch); }
            else if (ch < 0x20) { char b[8]; snprintf(b, sizeof b, "\\u%04x", ch); out_ += b; }
            else out_ += static_cast<char>(ch);
        }
        out_ += '"';
    }
public:
    Json& begin_object() { prefix(); out_ += '{'; first_.push_back(true); return *this; }
    Json& end_object() { out_ += '}'; first_.pop_back(); return *this; }
    Json& begin_array() { prefix(); out_ += '['; first_.push_back(true); return *this; }
    Json& end_array() { out_ += ']'; first_.pop_back(); return *this; }
    Json& key(const std::string& k) { prefix(); quoted(k); out_ += ':'; after_key_ = true; return *this; }
    Json& num(double v) {
        prefix();
        if (!std::isfinite(v)) { out_ += "null"; return *this; }
        char b[32];
        snprintf(b, sizeof b, "%.10g", v);
        out_ += b;
        return *this;
    }
    Json& integer(long long v) { prefix(); out_ += std::to_string(v); return *this; }
    Json& str(const std::string& s) { prefix(); quoted(s); return *this; }
    Json& boolean(bool v) { prefix(); out_ += v ? "true" : "false"; return *this; }
    Json& null() { prefix(); out_ += "null"; return *this; }
    // Shorthands for "key": value inside an object.
    Json& kv(const char* k, double v) { return key(k).num(v); }
    Json& kvi(const char* k, long long v) { return key(k).integer(v); }
    Json& kvs(const char* k, const std::string& v) { return key(k).str(v); }
    Json& kvb(const char* k, bool v) { return key(k).boolean(v); }
    const std::string& text() const { return out_; }
};

}  // namespace risk
