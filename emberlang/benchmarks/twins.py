"""The benchmark programs again, in Python.

Each function runs the same algorithm as the ``.ember`` file of the same name,
written the same way (same loops, same classes, same order of arithmetic), and
returns the same lines of output. The benchmark runner checks that the two
outputs are identical before it reports any timing, and uses these to answer
"how much slower is Ember than the Python it is written in?".
"""

from __future__ import annotations

import math


def fib(size: int) -> list[str]:
    def fib_(n):
        if n < 2:
            return n
        return fib_(n - 1) + fib_(n - 2)

    return [str(fib_(size))]


def binary_trees(size: int) -> list[str]:
    class Tree:
        def __init__(self, left, right):
            self.left = left
            self.right = right

        def count(self):
            if self.left is None:
                return 1
            return 1 + self.left.count() + self.right.count()

    def build(depth):
        if depth == 0:
            return Tree(None, None)
        return Tree(build(depth - 1), build(depth - 1))

    out = []
    max_depth = size
    stretch = build(max_depth + 1).count()
    out.append(f"stretch tree of depth {max_depth + 1} has {stretch} nodes")
    long_lived = build(max_depth)
    depth = 4
    while depth <= max_depth:
        trees = 1
        for _ in range(max_depth - depth + 4):
            trees = trees * 2
        nodes = 0
        for _ in range(trees):
            nodes = nodes + build(depth).count()
        out.append(f"{trees} trees of depth {depth} have {nodes} nodes")
        depth = depth + 2
    out.append(f"long-lived tree of depth {max_depth} has {long_lived.count()} nodes")
    return out


def nbody(size: int) -> list[str]:
    class Body:
        def __init__(self, x, y, z, vx, vy, vz, mass):
            self.x = x
            self.y = y
            self.z = z
            self.vx = vx
            self.vy = vy
            self.vz = vz
            self.mass = mass

    pi = 3.141592653589793
    solar_mass = 4 * pi * pi
    days = 365.24
    bodies = [
        Body(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, solar_mass),
        Body(
            4.84143144246472090,
            -1.16032004402742839,
            -0.103622044471123109,
            0.00166007664274403694 * days,
            0.00769901118419740425 * days,
            -0.0000690460016972063023 * days,
            0.000954791938424326609 * solar_mass,
        ),
        Body(
            8.34336671824457987,
            4.12479856412430479,
            -0.403523417114321381,
            -0.00276742510726862411 * days,
            0.00499852801234917238 * days,
            0.0000230417297573763929 * days,
            0.000285885980666130812 * solar_mass,
        ),
        Body(
            12.8943695621391310,
            -15.1111514016986312,
            -0.223307578892655734,
            0.00296460137564761618 * days,
            0.00237847173959480950 * days,
            -0.0000296589568540237556 * days,
            0.0000436624404335156298 * solar_mass,
        ),
        Body(
            15.3796971148509165,
            -25.9193146099879641,
            0.179258772950371181,
            0.00268067772490389322 * days,
            0.00162824170038242295 * days,
            -0.0000951592254519715870 * days,
            0.0000515138902046611451 * solar_mass,
        ),
    ]

    def offset_momentum():
        px = 0.0
        py = 0.0
        pz = 0.0
        for i in range(len(bodies)):
            b = bodies[i]
            px = px + b.vx * b.mass
            py = py + b.vy * b.mass
            pz = pz + b.vz * b.mass
        sun = bodies[0]
        sun.vx = -px / solar_mass
        sun.vy = -py / solar_mass
        sun.vz = -pz / solar_mass

    def energy():
        e = 0.0
        n = len(bodies)
        for i in range(n):
            a = bodies[i]
            e = e + 0.5 * a.mass * (a.vx * a.vx + a.vy * a.vy + a.vz * a.vz)
            for j in range(i + 1, n):
                b = bodies[j]
                dx = a.x - b.x
                dy = a.y - b.y
                dz = a.z - b.z
                e = e - a.mass * b.mass / math.sqrt(dx * dx + dy * dy + dz * dz)
        return e

    def advance(dt):
        n = len(bodies)
        for i in range(n):
            a = bodies[i]
            for j in range(i + 1, n):
                b = bodies[j]
                dx = a.x - b.x
                dy = a.y - b.y
                dz = a.z - b.z
                d2 = dx * dx + dy * dy + dz * dz
                mag = dt / (d2 * math.sqrt(d2))
                mb = b.mass * mag
                a.vx = a.vx - dx * mb
                a.vy = a.vy - dy * mb
                a.vz = a.vz - dz * mb
                ma = a.mass * mag
                b.vx = b.vx + dx * ma
                b.vy = b.vy + dy * ma
                b.vz = b.vz + dz * ma
        for i in range(n):
            b = bodies[i]
            b.x = b.x + dt * b.vx
            b.y = b.y + dt * b.vy
            b.z = b.z + dt * b.vz

    offset_momentum()
    out = [repr(energy())]
    for _ in range(size):
        advance(0.01)
    out.append(repr(energy()))
    return out


def spectral_norm(size: int) -> list[str]:
    def a(i, j):
        return 1.0 / ((i + j) * (i + j + 1) / 2 + i + 1)

    def times(v, n):
        out = []
        for i in range(n):
            total = 0.0
            for j in range(n):
                total = total + a(i, j) * v[j]
            out.append(total)
        return out

    def times_transposed(v, n):
        out = []
        for i in range(n):
            total = 0.0
            for j in range(n):
                total = total + a(j, i) * v[j]
            out.append(total)
        return out

    n = size
    u = []
    for _ in range(n):
        u.append(1.0)
    v = u
    for _ in range(10):
        v = times_transposed(times(u, n), n)
        u = times_transposed(times(v, n), n)
    vbv = 0.0
    vv = 0.0
    for i in range(n):
        vbv = vbv + u[i] * v[i]
        vv = vv + v[i] * v[i]
    return [repr(math.sqrt(vbv / vv))]


def strings(size: int) -> list[str]:
    def reverse(s):
        out = ""
        i = len(s) - 1
        while i >= 0:
            out = out + s[i]
            i = i - 1
        return out

    palindromes = 0
    total = 0
    last = ""
    for i in range(size):
        s = str(i * 7919)
        r = reverse(s)
        if s == r:
            palindromes = palindromes + 1
        last = s + "|" + r
        total = total + len(last)
    return [str(palindromes), str(total), last]


#: name -> (Python twin, default problem size, one-line description)
BENCHMARKS = {
    "fib": (fib, 27, "recursive calls"),
    "binary_trees": (binary_trees, 11, "allocation and method calls"),
    "nbody": (nbody, 8000, "floating point on object fields"),
    "spectral_norm": (spectral_norm, 80, "numeric loops over lists"),
    "strings": (strings, 60000, "building short strings"),
}
