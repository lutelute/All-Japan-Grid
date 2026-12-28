"""Batch power-flow solver for the reconstruction pipeline.

``run_powerflow(net, mode)`` is the solver used by ``build_and_solve`` and
the batch scripts: it runs DC or AC power flow and returns a flat summary
**dict** (convergence + loss / loading / voltage stats). The AC path walks
a Newton-Raphson fallback chain tuned so the AC-non-convergent west island
fails fast and falls back to DC instead of stalling for ~minutes on
Gauss-Seidel.

This is distinct from :func:`src.powerflow.powerflow_runner.run_powerflow`,
which returns a structured ``PowerFlowResult`` for the web server — same
name, different contract, different consumer. Promoted here from
``examples/run_powerflow_all`` so the dependency flows src <- scripts
(Phase C pipeline promotion); the example re-exports it for back-compat.
"""

from __future__ import annotations

import pandapower as pp

from src.powerflow import nr_guard

# 発散した NR で macOS の BLAS がプロセスごと落ちるのを例外に変える(src/powerflow/nr_guard.py)
nr_guard.install()


def run_powerflow(net, mode: str = "dc") -> dict:
    """Run DC or AC power flow; return a summary dict (``converged`` etc.)."""
    result = {"mode": mode, "converged": False}
    try:
        if mode == "dc":
            pp.rundcpp(net)
            result["converged"] = True
        else:
            # Solver fallback chain. The first attempts enforce generator
            # Q-limits (PV->PQ switching at the capability curve) — the
            # physical solution; later fallbacks relax them for
            # convergence, which run_powerflow reports via "solver".
            solvers = [
                {"algorithm": "nr", "init": "dc", "max_iteration": 100, "tolerance_mva": 1e-2,
                 "enforce_q_lims": True},
                {"algorithm": "nr", "init": "flat", "max_iteration": 100, "tolerance_mva": 1e-2,
                 "enforce_q_lims": True},
                {"algorithm": "nr", "init": "dc", "max_iteration": 100, "tolerance_mva": 1e-2},
                {"algorithm": "nr", "init": "dc", "max_iteration": 200, "tolerance_mva": 1e-1},
                {"algorithm": "nr", "init": "dc", "max_iteration": 300, "tolerance_mva": 1.0},
                {"algorithm": "nr", "init": "dc", "max_iteration": 300, "tolerance_mva": 10.0},
                # fdbx/fdxb/gs は除外: 単一同期島としての west AC は非収束で gs 5000反復が
                # ~105分の膠着を招くため。nr系のみで east/hokkaido/okinawa は収束し、単一島 west は
                # 速やかに非収束判定 -> DC にフォールバックする。
                # 注: run_full_powerflow_from_db.py の per-component slack 解法では west も数値収束
                # しうる(成分分割アーティファクト・運用解ではない、docs/reports/west_ac_convergence_2026-06-27.md)。
            ]
            last_err = ""
            for solver_opts in solvers:
                try:
                    pp.runpp(net, numba=True, **solver_opts)
                    if net.converged:
                        result["converged"] = True
                        result["solver"] = solver_opts["algorithm"]
                        result["tolerance_mva"] = solver_opts["tolerance_mva"]
                        result["q_lims_enforced"] = bool(
                            solver_opts.get("enforce_q_lims", False))
                        break
                except Exception as e:  # noqa: BLE001
                    last_err = f"{solver_opts['algorithm']}: {str(e)[:60]}"
                    continue
            if not result["converged"]:
                result["error"] = last_err or "all solvers failed to converge"

        if result.get("converged") or mode == "dc":
            if hasattr(net, "res_line") and len(net.res_line) > 0:
                active = net.line["in_service"]
                res = net.res_line.loc[active]
                result["total_loss_mw"] = float(res["pl_mw"].sum()) if "pl_mw" in res.columns else 0.0
                result["max_loading_pct"] = float(res["loading_percent"].max()) if "loading_percent" in res.columns else 0.0
                result["mean_loading_pct"] = float(res["loading_percent"].mean()) if "loading_percent" in res.columns else 0.0
                if "loading_percent" in res.columns:
                    result["n_line_overloaded"] = int((res["loading_percent"] > 100).sum())
            if hasattr(net, "res_trafo") and "loading_percent" in net.res_trafo.columns:
                lt = net.res_trafo.loc[net.trafo["in_service"], "loading_percent"].dropna()
                result["n_trafo_overloaded"] = int((lt > 100).sum())
                result["max_trafo_loading_pct"] = float(lt.max()) if len(lt) else 0.0
            if hasattr(net, "res_bus"):
                active_bus = net.bus["in_service"]
                res_bus = net.res_bus.loc[active_bus]
                result["vm_pu_mean"] = float(res_bus["vm_pu"].mean())
                result["vm_pu_min"] = float(res_bus["vm_pu"].min())
                result["vm_pu_max"] = float(res_bus["vm_pu"].max())
                result["va_deg_min"] = float(res_bus["va_degree"].min())
                result["va_deg_max"] = float(res_bus["va_degree"].max())
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)
    return result
