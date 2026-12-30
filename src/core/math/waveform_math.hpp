#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <functional>
#include <optional>
#include <string>
#include <vector>

namespace mixsim::core {

struct DecimatedBucket {
    double x_min = 0.0;
    double y_min = 0.0;
    double x_max = 0.0;
    double y_max = 0.0;
};

struct DecimatedPoint {
    double x = 0.0;
    double y = 0.0;
};

// Single-pass O(N) min-max envelope decimation over [x_start, x_end].
// Works on both std::vector<double> and ChunkedColumn<double> with zero copies.
template <typename XVec, typename YVec>
std::vector<DecimatedPoint> decimate_minmax(
    const XVec& x,
    const YVec& y,
    double x_start,
    double x_end,
    std::size_t max_buckets) {
    std::vector<DecimatedPoint> out;
    const std::size_t n = std::min(x.size(), y.size());
    if (n == 0 || max_buckets == 0 || x_end <= x_start) return out;

    // Binary search first index >= x_start.
    std::size_t lo = 0, hi = n;
    while (lo < hi) {
        std::size_t mid = lo + (hi - lo) / 2;
        if (x[mid] < x_start) lo = mid + 1;
        else hi = mid;
    }
    const std::size_t i_begin = (lo > 0) ? lo - 1 : 0;

    // Binary search last index <= x_end.
    lo = i_begin;
    hi = n;
    while (lo < hi) {
        std::size_t mid = lo + (hi - lo) / 2;
        if (x[mid] <= x_end) lo = mid + 1;
        else hi = mid;
    }
    const std::size_t i_end = std::min(n, lo + 1);
    const std::size_t count = (i_end > i_begin) ? (i_end - i_begin) : 0;
    if (count == 0) return out;

    // If points already fit inside 2 * max_buckets, return them verbatim.
    if (count <= max_buckets * 2) {
        out.reserve(count);
        for (std::size_t i = i_begin; i < i_end; ++i) {
            out.push_back({x[i], y[i]});
        }
        return out;
    }

    const double span = x_end - x_start;
    const double inv_bucket = static_cast<double>(max_buckets) / span;
    out.reserve(max_buckets * 2);

    std::size_t cur_bucket = static_cast<std::size_t>(-1);
    double bx_min = 0.0, by_min = 0.0;
    double bx_max = 0.0, by_max = 0.0;
    bool has_bucket = false;

    auto flush = [&]() {
        if (!has_bucket) return;
        if (bx_min < bx_max) {
            out.push_back({bx_min, by_min});
            out.push_back({bx_max, by_max});
        } else if (bx_max < bx_min) {
            out.push_back({bx_max, by_max});
            out.push_back({bx_min, by_min});
        } else {
            out.push_back({bx_min, by_min});
            if (by_max != by_min) out.push_back({bx_max, by_max});
        }
        has_bucket = false;
    };

    for (std::size_t i = i_begin; i < i_end; ++i) {
        const double xi = x[i];
        const double yi = y[i];
        double raw = (xi - x_start) * inv_bucket;
        if (raw < 0.0) raw = 0.0;
        std::size_t b = static_cast<std::size_t>(raw);
        if (b >= max_buckets) b = max_buckets - 1;

        if (!has_bucket || b != cur_bucket) {
            flush();
            cur_bucket = b;
            bx_min = bx_max = xi;
            by_min = by_max = yi;
            has_bucket = true;
        } else {
            if (yi < by_min) {
                by_min = yi;
                bx_min = xi;
            }
            if (yi > by_max) {
                by_max = yi;
                bx_max = xi;
            }
        }
    }
    flush();
    return out;
}

struct CursorMeasurement {
    double t_a = 0.0;
    double t_b = 0.0;
    double dt = 0.0;
    double freq_hz = 0.0;
    double y_a = 0.0;
    double y_b = 0.0;
    double dy = 0.0;
};

CursorMeasurement measure_cursors(double t_a, double t_b, double y_a, double y_b) noexcept;

double compute_db20(double mag, double floor_db = -300.0) noexcept;
double compute_rms(const std::vector<double>& x, const std::vector<double>& y);
double compute_avg(const std::vector<double>& x, const std::vector<double>& y);

struct SpectrumResult {
    std::vector<double> freq_hz;
    std::vector<double> magnitude;
    std::vector<double> phase_deg;
    double sample_rate_hz = 0.0;
    double fundamental_hz = 0.0;
    double fundamental_mag = 0.0;
    double thd_percent = 0.0;
};

// Resamples (time, signal) onto a uniform grid if needed, runs radix-2 FFT,
// estimates fundamental frequency via parabolic interpolation, and computes THD (%).
SpectrumResult compute_fft(const std::vector<double>& time,
                           const std::vector<double>& signal,
                           std::size_t n_fft = 0,
                           bool hann_window = true,
                           int max_harmonic = 10);

using TraceLookup = std::function<std::optional<std::vector<double>>(const std::string& name)>;

struct EvalResult {
    bool is_scalar = false;
    double scalar = 0.0;
    std::vector<double> samples;
};

// Evaluate waveform math expressions such as:
//   "V(out) - V(in)", "dB20(abs(V(out)))", "rms(V(out))", "thd(V(out))", "I(R1) * V(n1)"
EvalResult evaluate_expression(const std::string& expr,
                               const std::vector<double>& x,
                               const TraceLookup& lookup);

} // namespace mixsim::core
