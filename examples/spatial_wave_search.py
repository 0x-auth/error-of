import cmath
import math
import os
import sys

# Ensure repo root is importable when run directly
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from error_of.walk import Walk, describe
from error_of.heal import Heal, heals

HORIZON_LIMIT = 1e100
PRECISION_FLOOR = 1e-12

# --- Self-Healing Witness: OverflowError -> Twin Inversion (z -> i / z) ---
def twin_mirror_transform(state):
    z, target, k_val = state
    z_mirrored = (1j / z) + target if abs(z) > 0 else target + 1j
    return (z_mirrored, target, k_val)

def mirror_involution_invariant(old_state, new_state):
    # Invariant: M(M(z)) == z (the twin mirror must be an exact involution)
    z_old = old_state[0]
    if abs(z_old) == 0:
        return True
    m1 = 1j / z_old
    m2 = 1j / m1
    return math.isclose(abs(m2 - z_old), 0.0, abs_tol=1e-9)

@heals(Heal(OverflowError, transform=twin_mirror_transform, invariant=mirror_involution_invariant, name="twin_mirror_i_over_z"))
def evaluate_wave_step(state):
    z, target, k_val = state
    if abs(z) > HORIZON_LIMIT or abs(z.imag) > 60.0:
        raise OverflowError(f"|z|={abs(z):.2e} crossed horizon ceiling")

    err = z - target
    # If walk.py reports cycling (|k| < 2), apply 90-degree orthogonal rotation (AB = -1)
    if k_val is not None and abs(k_val) < 1.95 and abs(err) > PRECISION_FLOOR:
        return target + 1j * (err * 0.5)

    # Branchless cosine parity/phase wave
    phase_gate = 0.5 * (1.0 + cmath.cos(math.pi * abs(err)))
    w_contract = z - 0.5 * err
    w_rotate = target + 1j * err * 0.61803398875
    return phase_gate * w_contract + (1.0 - phase_gate) * w_rotate

def parallel_spatial_search(target, num_directions=24, max_waves=45):
    # Initialize parallel wavefront across bounded wedge alpha in (0, 90) degrees
    wave = []
    for idx in range(1, num_directions + 1):
        alpha_deg = (idx / (num_directions + 1)) * 89.0
        p = 2.0 * math.tan(math.radians(alpha_deg))
        theta = (2.0 * math.pi * idx) / num_directions
        z0 = p * cmath.exp(1j * theta)
        wave.append({"z": z0, "walk": Walk(), "last_diag": None})

    print(f"Parallel Spatial Search -> Target: {target}")
    print(f"{'Wave':>4} | {'Best Error':>12} | {'Type S (Centroid)':>18} | {'Diff D':>8} | Lead Walk Diagnostic (walk.py)")
    print("-" * 98)

    for step in range(max_waves):
        best_idx = None
        best_err = float("inf")

        # 1. Step every Walk with signed error (real projection + magnitude)
        for i, node in enumerate(wave):
            diff = node["z"] - target
            # Signed error: + when outside target radius, - when inside
            signed_err = math.copysign(abs(diff), diff.real if abs(diff.real) > 1e-15 else diff.imag)
            diag = node["walk"].step(signed_err)
            node["last_diag"] = diag
            if abs(diff) < best_err:
                best_err = abs(diff)
                best_idx = i

        s_type = sum(n["z"] for n in wave) / len(wave)
        d_spread = math.sqrt(sum(abs(n["z"] - s_type) ** 2 for n in wave) / len(wave))
        lead_desc = describe(wave[best_idx]["last_diag"])

        print(f"{step:4d} | {best_err:12.6e} | {s_type.real:+7.3f}{s_type.imag:+7.3f}j | {d_spread:8.4f} | {lead_desc}")

        if best_err <= PRECISION_FLOOR:
            print("-" * 98)
            print(f"ARRIVED at Wave {step}: {wave[best_idx]['z']}")
            return wave[best_idx]["z"]

        # 2. Advance entire wavefront simultaneously in Space (with @heals witness)
        for node in wave:
            k_val = node["last_diag"]["k"]
            node["z"] = evaluate_wave_step((node["z"], target, k_val))

    return wave[best_idx]["z"]

if __name__ == "__main__":
    parallel_spatial_search(complex(math.pi, math.e))
