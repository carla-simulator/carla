"""Shared control and geometry helpers for the flying-vehicle example."""

import math

# Convert N m to the centimeter/degree units expected by Unreal's physics API.
TORQUE_RPC_PER_NM = 10000.0 * 180.0 / math.pi


def limit(value, low, high):
    """Clamp a value to an inclusive range."""
    return min(high, max(low, value))


def smoothstep(fraction):
    """Return a smooth interpolation fraction between zero and one."""
    x = limit(fraction, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def dot(a, b):
    """Return the dot product of two CARLA vectors."""
    return a.x * b.x + a.y * b.y + a.z * b.z


def wrapped_degrees(angle):
    """Wrap an angle to the range [-180, 180)."""
    return (angle + 180.0) % 360.0 - 180.0
