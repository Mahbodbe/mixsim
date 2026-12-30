#include "core/math/waveform_math.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <complex>
#include <limits>
#include <numbers>
#include <stdexcept>

namespace mixsim::core {

CursorMeasurement measure_cursors(double t_a, double t_b, double y_a, double y_b) noexcept {
    CursorMeasurement m;
    m.t_a = t_a;
    m.t_b = t_b;
    m.dt = t_b - t_a;
    m.freq_hz = (m.dt != 0.0) ? (1.0 / std::fabs(m.dt)) : 0.0;
    m.y_a = y_a;
    m.y_b = y_b;
    m.dy = y_b - y_a;
    return m;
}

double compute_db20(double mag, double floor_db) noexcept {
    const double a = std::fabs(mag);
    if (a <= 0.0) return floor_db;
    const double db = 20.0 * std::log10(a);
    return db < floor_db ? floor_db : db;
}

double compute_rms(const std::vector<double>& x, const std::vector<double>& y) {
    if (y.empty()) return 0.0;
    if (x.size() == y.size() && y.size() >= 2) {
        const double span = x.back() - x.front();
        if (span > 0.0) {
            double area = 0.0;
            for (std::size_t i = 1; i < y.size(); ++i) {
                const double dt = x[i] - x[i - 1];
                area += 0.5 * (y[i - 1] * y[i - 1] + y[i] * y[i]) * dt;
            }
            return std::sqrt(std::max(0.0, area / span));
        }
    }
    double sum_sq = 0.0;
    for (double v : y) sum_sq += v * v;
    return std::sqrt(sum_sq / static_cast<double>(y.size()));
}

double compute_avg(const std::vector<double>& x, const std::vector<double>& y) {
    if (y.empty()) return 0.0;
    if (x.size() == y.size() && y.size() >= 2) {
        const double span = x.back() - x.front();
        if (span > 0.0) {
            double area = 0.0;
            for (std::size_t i = 1; i < y.size(); ++i) {
                const double dt = x[i] - x[i - 1];
                area += 0.5 * (y[i - 1] + y[i]) * dt;
            }
            return area / span;
        }
    }
    double sum = 0.0;
    for (double v : y) sum += v;
    return sum / static_cast<double>(y.size());
}

namespace {

std::size_t next_pow2(std::size_t v) noexcept {
    std::size_t p = 1;
    while (p < v) p <<= 1;
    return p;
}

std::size_t floor_pow2(std::size_t v) noexcept {
    std::size_t p = 1;
    while ((p << 1) <= v) p <<= 1;
    return p;
}

void fft_inplace(std::vector<std::complex<double>>& a) {
    const std::size_t n = a.size();
    for (std::size_t i = 1, j = 0; i < n; ++i) {
        std::size_t bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) std::swap(a[i], a[j]);
    }
    for (std::size_t len = 2; len <= n; len <<= 1) {
        const double ang = -2.0 * std::numbers::pi / static_cast<double>(len);
        const std::complex<double> wlen(std::cos(ang), std::sin(ang));
        for (std::size_t i = 0; i < n; i += len) {
            std::complex<double> w(1.0, 0.0);
            for (std::size_t j = 0; j < len / 2; ++j) {
                const auto u = a[i + j];
                const auto v = a[i + j + len / 2] * w;
                a[i + j] = u + v;
                a[i + j + len / 2] = u - v;
                w *= wlen;
            }
        }
    }
}

std::vector<double> resample_uniform(const std::vector<double>& t,
                                     const std::vector<double>& y,
                                     std::size_t n_out) {
    std::vector<double> out(n_out, 0.0);
    if (t.size() < 2 || y.size() < 2 || n_out < 2) return out;
    const double t0 = t.front();
    const double span = t.back() - t0;
    if (span <= 0.0) return out;

    const double dt = span / static_cast<double>(n_out);
    std::size_t j = 0;
    for (std::size_t i = 0; i < n_out; ++i) {
        const double ti = t0 + static_cast<double>(i) * dt;
        while (j + 2 < t.size() && t[j + 1] < ti) ++j;
        const double seg = t[j + 1] - t[j];
        if (seg <= 0.0) {
            out[i] = y[j];
        } else {
            const double alpha = (ti - t[j]) / seg;
            out[i] = y[j] + alpha * (y[j + 1] - y[j]);
        }
    }
    return out;
}

bool is_uniform(const std::vector<double>& t) noexcept {
    if (t.size() < 3) return true;
    const double dt0 = t[1] - t[0];
    if (dt0 <= 0.0) return false;
    const double tol = dt0 * 1e-6;
    for (std::size_t i = 2; i < t.size(); ++i) {
        if (std::fabs((t[i] - t[i - 1]) - dt0) > tol) return false;
    }
    return true;
}

} // namespace

SpectrumResult compute_fft(const std::vector<double>& time,
                           const std::vector<double>& signal,
                           std::size_t n_fft,
                           bool hann_window,
                           int max_harmonic) {
    SpectrumResult res;
    if (time.size() < 4 || signal.size() != time.size()) return res;
    const double span = time.back() - time.front();
    if (span <= 0.0) return res;

    if (n_fft == 0) {
        n_fft = is_uniform(time) ? floor_pow2(signal.size()) : next_pow2(signal.size());
    } else {
        n_fft = next_pow2(n_fft);
    }
    if (n_fft < 8) n_fft = 8;

    std::vector<double> uniform;
    double fs = 0.0;
    if (is_uniform(time) && signal.size() >= n_fft) {
        uniform.assign(signal.begin(), signal.begin() + static_cast<std::ptrdiff_t>(n_fft));
        fs = 1.0 / (time[1] - time[0]);
    } else {
        uniform = resample_uniform(time, signal, n_fft);
        fs = static_cast<double>(n_fft) / span;
    }
    res.sample_rate_hz = fs;

    std::vector<std::complex<double>> buf(n_fft);
    double win_sum = 0.0;
    for (std::size_t i = 0; i < n_fft; ++i) {
        double w = 1.0;
        if (hann_window) {
            w = 0.5 * (1.0 - std::cos(2.0 * std::numbers::pi * static_cast<double>(i) /
                                      static_cast<double>(n_fft)));
        }
        buf[i] = std::complex<double>(uniform[i] * w, 0.0);
        win_sum += w;
    }

    fft_inplace(buf);

    const std::size_t half = n_fft / 2;
    res.freq_hz.resize(half + 1);
    res.magnitude.resize(half + 1);
    res.phase_deg.resize(half + 1);

    const double df = fs / static_cast<double>(n_fft);
    constexpr double kRadToDeg = 57.2957795130823208768;
    for (std::size_t k = 0; k <= half; ++k) {
        res.freq_hz[k] = static_cast<double>(k) * df;
        const double scale = (k == 0 || k == half) ? (1.0 / win_sum) : (2.0 / win_sum);
        res.magnitude[k] = std::abs(buf[k]) * scale;
        res.phase_deg[k] = std::arg(buf[k]) * kRadToDeg;
    }

    // Find fundamental peak (skip DC bin 0).
    std::size_t k1 = 1;
    for (std::size_t k = 2; k < half; ++k) {
        if (res.magnitude[k] > res.magnitude[k1]) k1 = k;
    }
    res.fundamental_mag = res.magnitude[k1];
    double f0 = res.freq_hz[k1];

    // Parabolic interpolation on log magnitude for sub-bin frequency accuracy.
    if (k1 > 1 && k1 + 1 < half) {
        const double y_l = std::log(std::max(res.magnitude[k1 - 1], 1e-30));
        const double y_c = std::log(std::max(res.magnitude[k1], 1e-30));
        const double y_r = std::log(std::max(res.magnitude[k1 + 1], 1e-30));
        const double denom = y_l - 2.0 * y_c + y_r;
        if (std::fabs(denom) > 1e-18) {
            const double delta = 0.5 * (y_l - y_r) / denom;
            f0 = (static_cast<double>(k1) + std::clamp(delta, -0.5, 0.5)) * df;
        }
    }
    res.fundamental_hz = f0;

    // Energy-summed THD across harmonics 2..max_harmonic.
    if (f0 > 0.0 && res.fundamental_mag > 0.0) {
        const int radius = hann_window ? 2 : 0;
        const double window_power_corr = hann_window ? (2.0 / 3.0) : 1.0; // Hann ENBW=1.5 bins
        auto band_rms_sq = [&](double freq) -> double {
            const auto center = static_cast<std::ptrdiff_t>(std::llround(freq / df));
            if (center <= 0 || static_cast<std::size_t>(center) >= half) return 0.0;
            double p = 0.0;
            const std::ptrdiff_t lo = std::max<std::ptrdiff_t>(1, center - radius);
            const std::ptrdiff_t hi = std::min<std::ptrdiff_t>(static_cast<std::ptrdiff_t>(half) - 1, center + radius);
            for (std::ptrdiff_t k = lo; k <= hi; ++k) {
                const double m = res.magnitude[static_cast<std::size_t>(k)];
                p += m * m;
            }
            return p * window_power_corr;
        };

        const double p1 = band_rms_sq(f0);
        double ph = 0.0;
        for (int h = 2; h <= max_harmonic; ++h) {
            const double fh = f0 * static_cast<double>(h);
            if (fh >= fs * 0.5) break;
            ph += band_rms_sq(fh);
        }
        if (p1 > 0.0) {
            res.thd_percent = 100.0 * std::sqrt(ph / p1);
        }
    }

    return res;
}

namespace {

std::string to_lower(std::string s) {
    for (char& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

class ExprParser {
public:
    ExprParser(const std::string& expr, const std::vector<double>& x, const TraceLookup& lookup)
        : s_(expr), x_(x), lookup_(lookup) {}

    EvalResult parse() {
        skip_ws();
        if (pos_ >= s_.size()) throw std::runtime_error("Empty expression");
        auto val = parse_add();
        skip_ws();
        if (pos_ != s_.size()) {
            throw std::runtime_error("Unexpected character at position " + std::to_string(pos_) +
                                     ": '" + s_.substr(pos_) + "'");
        }
        return val;
    }

private:
    const std::string& s_;
    const std::vector<double>& x_;
    const TraceLookup& lookup_;
    std::size_t pos_ = 0;

    void skip_ws() {
        while (pos_ < s_.size() && std::isspace(static_cast<unsigned char>(s_[pos_]))) ++pos_;
    }

    bool match(char c) {
        skip_ws();
        if (pos_ < s_.size() && s_[pos_] == c) {
            ++pos_;
            return true;
        }
        return false;
    }

    static EvalResult make_scalar(double v) {
        EvalResult r;
        r.is_scalar = true;
        r.scalar = v;
        return r;
    }

    static EvalResult make_vec(std::vector<double> v) {
        EvalResult r;
        r.is_scalar = false;
        r.samples = std::move(v);
        return r;
    }

    template <typename Fn>
    EvalResult binary(const EvalResult& a, const EvalResult& b, Fn fn) {
        if (a.is_scalar && b.is_scalar) return make_scalar(fn(a.scalar, b.scalar));
        if (a.is_scalar) {
            std::vector<double> out(b.samples.size());
            for (std::size_t i = 0; i < out.size(); ++i) out[i] = fn(a.scalar, b.samples[i]);
            return make_vec(std::move(out));
        }
        if (b.is_scalar) {
            std::vector<double> out(a.samples.size());
            for (std::size_t i = 0; i < out.size(); ++i) out[i] = fn(a.samples[i], b.scalar);
            return make_vec(std::move(out));
        }
        const std::size_t n = std::min(a.samples.size(), b.samples.size());
        std::vector<double> out(n);
        for (std::size_t i = 0; i < n; ++i) out[i] = fn(a.samples[i], b.samples[i]);
        return make_vec(std::move(out));
    }

    template <typename Fn>
    EvalResult unary_map(const EvalResult& a, Fn fn) {
        if (a.is_scalar) return make_scalar(fn(a.scalar));
        std::vector<double> out(a.samples.size());
        for (std::size_t i = 0; i < out.size(); ++i) out[i] = fn(a.samples[i]);
        return make_vec(std::move(out));
    }

    EvalResult parse_add() {
        auto lhs = parse_mul();
        while (true) {
            if (match('+')) lhs = binary(lhs, parse_mul(), [](double a, double b) { return a + b; });
            else if (match('-')) lhs = binary(lhs, parse_mul(), [](double a, double b) { return a - b; });
            else break;
        }
        return lhs;
    }

    EvalResult parse_mul() {
        auto lhs = parse_pow();
        while (true) {
            if (match('*')) lhs = binary(lhs, parse_pow(), [](double a, double b) { return a * b; });
            else if (match('/')) lhs = binary(lhs, parse_pow(), [](double a, double b) {
                return b == 0.0 ? std::numeric_limits<double>::quiet_NaN() : a / b;
            });
            else break;
        }
        return lhs;
    }

    EvalResult parse_pow() {
        auto base = parse_unary();
        if (match('^')) {
            auto exp = parse_pow();
            return binary(base, exp, [](double a, double b) { return std::pow(a, b); });
        }
        return base;
    }

    EvalResult parse_unary() {
        if (match('+')) return parse_unary();
        if (match('-')) return unary_map(parse_unary(), [](double v) { return -v; });
        return parse_primary();
    }

    EvalResult parse_primary() {
        skip_ws();
        if (pos_ >= s_.size()) throw std::runtime_error("Unexpected end of expression");

        if (match('(')) {
            auto v = parse_add();
            if (!match(')')) throw std::runtime_error("Missing closing ')'");
            return v;
        }

        if (std::isdigit(static_cast<unsigned char>(s_[pos_])) || s_[pos_] == '.') {
            return parse_number();
        }

        if (std::isalpha(static_cast<unsigned char>(s_[pos_])) || s_[pos_] == '_') {
            const std::size_t start = pos_;
            while (pos_ < s_.size() &&
                   (std::isalnum(static_cast<unsigned char>(s_[pos_])) ||
                    s_[pos_] == '_' || s_[pos_] == '.' || s_[pos_] == '#')) {
                ++pos_;
            }
            const std::string ident = s_.substr(start, pos_ - start);
            const std::string low = to_lower(ident);

            skip_ws();
            if (pos_ < s_.size() && s_[pos_] == '(') {
                // Trace reference V(...) / I(...) or function call.
                if (low == "v" || low == "i") {
                    ++pos_;
                    const std::size_t inner_start = pos_;
                    int depth = 1;
                    while (pos_ < s_.size() && depth > 0) {
                        if (s_[pos_] == '(') ++depth;
                        else if (s_[pos_] == ')') --depth;
                        if (depth > 0) ++pos_;
                    }
                    if (depth != 0) throw std::runtime_error("Unclosed " + ident + "(...)");
                    std::string node = s_.substr(inner_start, pos_ - inner_start);
                    ++pos_; // consume ')'
                    // Trim spaces
                    auto l = node.find_first_not_of(" \t");
                    auto r = node.find_last_not_of(" \t");
                    if (l != std::string::npos) node = node.substr(l, r - l + 1);
                    std::string key = ident + "(" + node + ")";
                    if (auto found = lookup_(key)) return make_vec(std::move(*found));
                    if (auto found = lookup_(to_lower(key))) return make_vec(std::move(*found));
                    if (low == "v") {
                        if (auto found = lookup_(node)) return make_vec(std::move(*found));
                    }
                    throw std::runtime_error("Unknown trace: " + key);
                }

                // Regular math function call
                ++pos_;
                auto arg = parse_add();
                if (!match(')')) throw std::runtime_error("Missing ')' after " + ident);
                return eval_func(low, arg);
            }

            if (low == "pi") return make_scalar(std::numbers::pi);
            if (auto found = lookup_(ident)) return make_vec(std::move(*found));
            if (auto found = lookup_(low)) return make_vec(std::move(*found));
            throw std::runtime_error("Unknown identifier: " + ident);
        }

        throw std::runtime_error("Unexpected token at position " + std::to_string(pos_));
    }

    EvalResult parse_number() {
        const std::size_t start = pos_;
        while (pos_ < s_.size() &&
               (std::isdigit(static_cast<unsigned char>(s_[pos_])) || s_[pos_] == '.')) {
            ++pos_;
        }
        if (pos_ < s_.size() && (s_[pos_] == 'e' || s_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < s_.size() && (s_[pos_] == '+' || s_[pos_] == '-')) ++pos_;
            while (pos_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[pos_]))) ++pos_;
        }
        double val = std::stod(s_.substr(start, pos_ - start));
        // Optional SPICE SI suffix
        if (pos_ < s_.size() && std::isalpha(static_cast<unsigned char>(s_[pos_]))) {
            const std::size_t suf_start = pos_;
            while (pos_ < s_.size() && std::isalpha(static_cast<unsigned char>(s_[pos_]))) ++pos_;
            const std::string suf = to_lower(s_.substr(suf_start, pos_ - suf_start));
            if (suf == "meg") val *= 1e6;
            else if (suf == "g") val *= 1e9;
            else if (suf == "k") val *= 1e3;
            else if (suf == "m") val *= 1e-3;
            else if (suf == "u") val *= 1e-6;
            else if (suf == "n") val *= 1e-9;
            else if (suf == "p") val *= 1e-12;
            else if (suf == "f") val *= 1e-15;
            else throw std::runtime_error("Unknown numeric suffix: " + suf);
        }
        return make_scalar(val);
    }

    EvalResult eval_func(const std::string& fn, const EvalResult& arg) {
        if (fn == "db20") return unary_map(arg, [](double v) { return compute_db20(v); });
        if (fn == "abs") return unary_map(arg, [](double v) { return std::fabs(v); });
        if (fn == "sqrt") return unary_map(arg, [](double v) { return std::sqrt(v); });
        if (fn == "log10") return unary_map(arg, [](double v) { return std::log10(v); });
        if (fn == "ln" || fn == "log") return unary_map(arg, [](double v) { return std::log(v); });
        if (fn == "sin") return unary_map(arg, [](double v) { return std::sin(v); });
        if (fn == "cos") return unary_map(arg, [](double v) { return std::cos(v); });
        if (fn == "tan") return unary_map(arg, [](double v) { return std::tan(v); });

        if (fn == "rms") {
            return make_scalar(arg.is_scalar ? std::fabs(arg.scalar) : compute_rms(x_, arg.samples));
        }
        if (fn == "avg" || fn == "mean") {
            return make_scalar(arg.is_scalar ? arg.scalar : compute_avg(x_, arg.samples));
        }
        if (fn == "min") {
            if (arg.is_scalar) return arg;
            if (arg.samples.empty()) return make_scalar(0.0);
            return make_scalar(*std::min_element(arg.samples.begin(), arg.samples.end()));
        }
        if (fn == "max") {
            if (arg.is_scalar) return arg;
            if (arg.samples.empty()) return make_scalar(0.0);
            return make_scalar(*std::max_element(arg.samples.begin(), arg.samples.end()));
        }
        if (fn == "thd") {
            if (arg.is_scalar) return make_scalar(0.0);
            return make_scalar(compute_fft(x_, arg.samples).thd_percent);
        }
        if (fn == "freq") {
            if (arg.is_scalar) return make_scalar(0.0);
            return make_scalar(compute_fft(x_, arg.samples).fundamental_hz);
        }
        throw std::runtime_error("Unknown function: " + fn);
    }
};

} // namespace

EvalResult evaluate_expression(const std::string& expr,
                               const std::vector<double>& x,
                               const TraceLookup& lookup) {
    ExprParser parser(expr, x, lookup);
    return parser.parse();
}

} // namespace mixsim::core
