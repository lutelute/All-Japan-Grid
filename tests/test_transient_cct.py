"""過渡安定度の道具を、等面積法で臨界除去時間(CCT)が閉じた式で出る 1 機無限大母線に当てる。

系は Kundur 例 13.1 の定数で、線を外さずに事故を除去する(この道具は線の開放を持たない)。
古典機は、同期リアクタンスと過渡リアクタンスを等しく置いて 4 次の機械の中で作る。
相差角を測る相手として、無限大母線に慣性のごく大きい機械を 1 台置く。
"""
from __future__ import annotations

import cmath
import math

import numpy as np
import pytest
import scipy.sparse as sp

from src.dynamics.analysis.transient import TransientAnalysis
from src.dynamics.models.sync_generator import GeneratorParams, SyncGenerator
from src.dynamics.simulation.dae_solver import DAESolver, FaultEvent, SolverConfig
from src.dynamics.simulation.dae_system import DAESystem, SystemData
from src.dynamics.simulation.initializer import initialize_generators

W = 2 * math.pi * 60
XD, XT, X1, X2, EB = 0.3, 0.15, 0.5, 0.93, 0.90081
INF, FAULT, TERM = 0, 1, 2          # 無限大母線、変圧器の高圧側(事故点)、発電機の端子
XL = 1 / (1 / X1 + 1 / X2)


def operating_point(p: float) -> tuple[complex, complex]:
    """端子電圧 1.0 pu・有効電力 p のときの、端子の電圧と電流。"""
    vt = cmath.rect(1.0, math.asin(p * (XT + XL) / EB))
    return vt, (vt - EB) / (1j * (XT + XL))


def smib(p: float = 0.9, h: float = 3.5) -> tuple[TransientAnalysis, np.ndarray, np.ndarray]:
    y = np.zeros((3, 3), complex)
    for a, b, x in ((TERM, FAULT, XT), (FAULT, INF, X1), (FAULT, INF, X2)):
        y[a, a] += 1 / (1j * x)
        y[b, b] += 1 / (1j * x)
        y[a, b] -= 1 / (1j * x)
        y[b, a] -= 1 / (1j * x)
    vt, i = operating_point(p)
    s = vt * i.conjugate()
    v0 = np.array([EB, vt - 1j * XT * i, vt])
    common = dict(D=0, Ra=0, Xd=XD, Xq=XD, Xd_p=XD, Xq_p=XD, Td0_p=1e6, Tq0_p=1e6, S_rated_mva=100, omega_s=W)
    gens = [SyncGenerator(GeneratorParams(H=h, bus_id=TERM, name="G", **common)),
            SyncGenerator(GeneratorParams(H=1e6, bus_id=INF, name="INF", **common))]
    ini = initialize_generators(gens, [TERM, INF], v0, np.array([100 * s.real, 0.0]), np.array([100 * s.imag, 0.0]))
    system = DAESystem(SystemData(
        generators=gens, gen_bus_idx=[TERM, INF], Y_bus=sp.csr_matrix(y), nb=3, ng=2,
        slack_bus=INF, V0_slack=complex(EB), Efd=ini["Efd0"], Pm=ini["Pm0"]))
    return TransientAnalysis(system, SolverConfig(dt=0.01, t_end=5.0)), ini["x0"], v0


@pytest.mark.parametrize("dt, t_fault", [(0.01, 0.1), (0.01, 0.6), (0.0025, 0.6)])
def test_speed_at_clearing_does_not_depend_on_the_step(dt, t_fault):
    """事故中は出力 0 で加速が一定なので、除去の時の速度の偏差は P×長さ/(2H) になる。"""
    ta, x0, v0 = smib()
    r = DAESolver(ta.system, SolverConfig(dt=dt, t_end=1.0)).run(
        x0, v0, [FaultEvent(t_fault, t_fault + 0.13, FAULT)])
    k = np.searchsorted(r.t, t_fault + 0.13 - 1e-9)
    assert r.gen_data["omega"][k, 0] - 1 == pytest.approx(0.9 * 0.13 / (2 * 3.5), rel=1e-6)
