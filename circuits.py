"""Native pyqpanda3 port of the author's public 12-circuit PoC.

Angles, seed RNG call order, circuit order and CHSH choice metadata are preserved.
The larger circuit family described in the paper is absent from the public PoC.
"""

from dataclasses import dataclass
import math
from pyqpanda3.core import QProg, H, CNOT, RX, RY, measure
from pyqpanda3.intermediate_compiler import convert_qprog_to_originir
from seed import seed_to_rng

NUM_CIRCUITS = 12


@dataclass
class SessionCircuit:
    program: QProg
    metadata: dict

    def originir(self) -> str:
        return convert_qprog_to_originir(self.program, precision=17)


def _measure(program: QProg, metadata: dict) -> SessionCircuit:
    program << measure(0, 0) << measure(1, 1)
    return SessionCircuit(program, metadata)


def bell_state_circuit() -> SessionCircuit:
    return _measure(QProg() << H(0) << CNOT(0, 1), {"type": "bell"})


def chsh_circuit(theta_a: float, theta_ap: float, theta_b: float,
                 theta_bp: float, choice: int) -> SessionCircuit:
    mapping = {0: (theta_a, theta_b), 1: (theta_a, theta_bp),
               2: (theta_ap, theta_b), 3: (theta_ap, theta_bp)}
    ang_a, ang_b = mapping[choice]
    prog = QProg() << H(0) << CNOT(0, 1) << RY(0, 2 * ang_a) << RY(1, 2 * ang_b)
    return _measure(prog, {"type": "chsh", "choice": choice})


def random_entangling(rng) -> SessionCircuit:
    prog = QProg()
    for q in range(2):
        prog << RX(q, rng.random() * 2 * math.pi) << RY(q, rng.random() * 2 * math.pi)
    prog << CNOT(0, 1)
    return _measure(prog, {"type": "rand"})


def generate_session_circuits(seed: str) -> list[SessionCircuit]:
    rng = seed_to_rng(seed)
    choices = [0, 1, 2, 3]
    rng.shuffle(choices)
    circuits = []
    for i in range(NUM_CIRCUITS):
        if i % 3 == 0:
            circuits.append(bell_state_circuit())
        elif i % 3 == 1:
            circuits.append(chsh_circuit(0, math.pi / 4, math.pi / 8, -math.pi / 8,
                                         choices[i // 3]))
        else:
            circuits.append(random_entangling(rng))
    return circuits
