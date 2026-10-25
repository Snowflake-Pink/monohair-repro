"""C: deterministic haircut and perm operations with portable file handoff."""

__version__ = "0.2.0"


def apply_plan(*args, **kwargs):
    from .pipeline import apply_plan as apply
    return apply(*args, **kwargs)


def verify_bundle(*args, **kwargs):
    from .pipeline import verify_bundle as verify
    return verify(*args, **kwargs)
