"""Per-customer "days late" models: how many days after the due date a customer actually pays.

Every model is a probability table over whole days (a PMF on the grid lateness_min..lateness_max).
Working with a table instead of a formula makes everything exact and cheap:

* **Empirical + smoothing.** Each past payment (paid on or before as_of) puts a small Gaussian
  bump (bandwidth `kde_bandwidth` days) at its days-late value. This keeps real shapes: Maple Leaf
  Preserves is usually on time but sometimes ~45 days late, a bimodal pattern a single normal
  distribution would smear into "always ~15 days late".
* **Recency.** A payment's weight halves every `recency_half_life_days`, so drifting behaviour
  is followed.
* **Shrinkage.** A customer with few payments is blended with the population of all customers:
  own weight = n / (n + shrinkage_k). Two invoices are not enough to trust on their own.
* **Priors without history** (e.g. Northern Harvest Foods): small firms ~N(3, 6) days late; large
  companies a later, right-skewed gamma (mean ~11 days). Stated terms that differ from ours (a
  "75 days" onboarding email) move the due date itself; see inputs.py.
* **Overdue invoices** are sampled *conditional on not being paid yet*: only the part of the
  table beyond today counts. If almost nothing is left there (an invoice later than anything the
  customer ever did), an exponential tail with mean `tail_mean_days` takes over.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np

from forecast.config import ForecastConfig


def grid(cfg: ForecastConfig) -> np.ndarray:
    return np.arange(cfg.lateness_min, cfg.lateness_max + 1)


def _normalise(p: np.ndarray) -> np.ndarray:
    s = p.sum()
    return p / s if s > 0 else p


def delta_pmf(cfg: ForecastConfig, value: float) -> np.ndarray:
    g = grid(cfg)
    p = np.zeros(len(g))
    p[int(np.clip(round(value), g[0], g[-1])) - g[0]] = 1.0
    return p


def kernel_pmf(cfg: ForecastConfig, values, weights=None, bandwidth: float | None = None) -> np.ndarray:
    """Weighted sum of Gaussian bumps at `values` (a delta per value when bandwidth is 0)."""
    values = np.asarray(values, dtype=float)
    weights = np.ones(len(values)) if weights is None else np.asarray(weights, dtype=float)
    bw = cfg.kde_bandwidth if bandwidth is None else bandwidth
    g = grid(cfg).astype(float)
    if len(values) == 0:
        return np.zeros(len(g))
    if bw <= 0:
        p = np.zeros(len(g))
        np.add.at(p, np.clip(np.round(values).astype(int), g[0], g[-1]).astype(int) - int(g[0]), weights)
        return _normalise(p)
    dens = np.exp(-0.5 * ((g[None, :] - values[:, None]) / bw) ** 2)
    dens /= dens.sum(axis=1, keepdims=True)
    return _normalise((weights[:, None] * dens).sum(axis=0))


def normal_pmf(cfg: ForecastConfig, mean: float, sd: float) -> np.ndarray:
    return kernel_pmf(cfg, [mean], bandwidth=max(sd, 1e-9))


def gamma_pmf(cfg: ForecastConfig, shape: float, scale: float, offset: float) -> np.ndarray:
    g = grid(cfg).astype(float)
    x = g - offset
    p = np.where(x > 0, np.power(np.clip(x, 1e-9, None), shape - 1) * np.exp(-x / scale), 0.0)
    return _normalise(p)


def shift_pmf(pmf: np.ndarray, days: int) -> np.ndarray:
    """Move the whole distribution by `days` (mass pushed past the edges piles up on the edge)."""
    if days == 0:
        return pmf
    out = np.zeros_like(pmf)
    idx = np.clip(np.arange(len(pmf)) + days, 0, len(pmf) - 1)
    np.add.at(out, idx, pmf)
    return out


def remap_pmf(cfg: ForecastConfig, pmf: np.ndarray, fn) -> np.ndarray:
    """New PMF of fn(L) for integer-valued fn (vectorised over the grid)."""
    g = grid(cfg)
    new = np.clip(np.round(fn(g)).astype(int), g[0], g[-1]) - g[0]
    out = np.zeros_like(pmf)
    np.add.at(out, new, pmf)
    return out


def quantile(cfg: ForecastConfig, pmf: np.ndarray, q: float) -> float:
    c = np.cumsum(pmf)
    return float(grid(cfg)[min(np.searchsorted(c, q - 1e-12), len(c) - 1)])


@dataclass
class LatenessModel:
    customer_id: int
    pmf: np.ndarray
    kind: str                 # empirical | shrunk | prior | fixed
    n_paid: int
    own_weight: float

    def mean(self, cfg: ForecastConfig) -> float:
        return float((grid(cfg) * self.pmf).sum())

    def describe(self, cfg: ForecastConfig) -> dict:
        return {"customer_id": self.customer_id, "model": self.kind, "n_paid": self.n_paid,
                "own_weight": round(self.own_weight, 2), "mean_days_late": round(self.mean(cfg), 1),
                "median_days_late": quantile(cfg, self.pmf, 0.5), "p90_days_late": quantile(cfg, self.pmf, 0.9)}


def _recency_weights(cfg: ForecastConfig, paid_dates, as_of: date) -> np.ndarray:
    age = np.array([(as_of - date.fromisoformat(str(d)[:10])).days for d in paid_dates], dtype=float)
    return 0.5 ** (np.clip(age, 0, None) / cfg.recency_half_life_days)


def prior_pmf(cfg: ForecastConfig, is_large: bool) -> np.ndarray:
    if is_large:
        return gamma_pmf(cfg, cfg.prior_large_shape, cfg.prior_large_scale, cfg.prior_large_offset)
    return normal_pmf(cfg, cfg.prior_small_mean, cfg.prior_small_sd)


def build_models(cfg: ForecastConfig, as_of: date, customers: dict[int, dict], paid_history: list[dict],
                 customer_stats: dict[int, dict]) -> dict[int, LatenessModel]:
    """One LatenessModel per customer, from invoices paid on or before as_of only.

    customers: {id: {"is_large_company": bool, ...}}; paid_history: snapshot["paid_invoice_history"];
    customer_stats: snapshot["customer_stats"] (used in zero-variance mode: avg rounded, like
    seed/projection.py).
    """
    hist = [h for h in paid_history if str(h["paid_date"])[:10] <= as_of.isoformat()]
    by_cust: dict[int, list[dict]] = {}
    for h in hist:
        by_cust.setdefault(h["customer_id"], []).append(h)
    ids = sorted(set(customers) | set(customer_stats) | set(by_cust))

    if cfg.zero_variance:
        out = {}
        for cid in ids:
            avg = (customer_stats.get(cid) or {}).get("avg_days_late")
            out[cid] = LatenessModel(cid, delta_pmf(cfg, round(float(avg or 0))), "fixed",
                                     len(by_cust.get(cid, [])), 1.0)
        return out

    if hist:
        pop = kernel_pmf(cfg, [h["days_late"] for h in hist],
                         _recency_weights(cfg, [h["paid_date"] for h in hist], as_of))
    else:
        pop = prior_pmf(cfg, False)
    models = {}
    for cid in ids:
        rows = by_cust.get(cid, [])
        n = len(rows)
        large = bool((customers.get(cid) or {}).get("is_large_company"))
        if n == 0:
            models[cid] = LatenessModel(cid, prior_pmf(cfg, large), "prior", 0, 0.0)
            continue
        own = kernel_pmf(cfg, [r["days_late"] for r in rows],
                         _recency_weights(cfg, [r["paid_date"] for r in rows], as_of))
        alpha = n / (n + cfg.shrinkage_k)
        pmf = _normalise(alpha * own + (1 - alpha) * pop)
        models[cid] = LatenessModel(cid, pmf, "empirical" if alpha >= 0.75 else "shrunk", n, alpha)
    return models


def sample_conditional(cfg: ForecastConfig, pmf: np.ndarray, lower: int, u: np.ndarray,
                       u_tail: np.ndarray) -> np.ndarray:
    """Draw days-late values L >= lower by inverse CDF (common random numbers: u fixed per entity).

    lower = 1 - due_day: the invoice is unpaid at as_of, so it pays on day 1 or later.
    Falls back to lower + exponential(tail_mean_days) when less than tail_min_mass is left.
    In zero-variance mode no conditioning is done (the caller clips to day 1, like projection.py).
    """
    g = grid(cfg)
    if cfg.zero_variance:
        cdf = np.cumsum(pmf)
        return g[np.minimum(np.searchsorted(cdf, u * cdf[-1]), len(g) - 1)]
    k = int(np.clip(lower - g[0], 0, len(g)))
    below = pmf[:k].sum()
    remaining = 1.0 - below
    if remaining < cfg.tail_min_mass or k >= len(g):
        return lower + np.floor(-cfg.tail_mean_days * np.log1p(-u_tail)).astype(int)
    cdf = np.cumsum(pmf)
    target = below + u * remaining
    return g[np.minimum(np.searchsorted(cdf, target, side="left"), len(g) - 1)]
