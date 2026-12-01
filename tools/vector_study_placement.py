"""Bound viewport-independent movement of a vector study annotation appearance."""

from fractions import Fraction
import math
import struct

from annotation_ink import exact_decimal


# Research bound: at most 1/1024 pixel at the 576-DPI verification scale.
RESEARCH_BOUND_PT = Fraction(1, 8 * 1024)


def _ratio(value):
    return value if isinstance(value, Fraction) else Fraction(exact_decimal(value))


def _geometry(rect, bbox, matrix):
    if (len(rect), len(bbox), len(matrix)) != (4, 4, 6):
        raise ValueError('Invalid annotation geometry.')
    target = tuple(map(_ratio, rect))
    box = tuple(map(_ratio, bbox))
    a, b, c, d, e, f = map(_ratio, matrix)
    if (target[2] <= target[0] or target[3] <= target[1] or
            box[2] <= box[0] or box[3] <= box[1] or a*d == b*c):
        raise ValueError('Degenerate annotation geometry.')
    corners = [(a*x+c*y+e, b*x+d*y+f) for x in box[::2] for y in box[1::2]]
    return target, box, (a, b, c, d, e, f), corners


def _fit(target, bounds):
    left,bottom,right,top = bounds
    if right <= left or top <= bottom:
        raise ValueError('Appearance bounds collapsed during placement.')
    sx = (target[2]-target[0])/(right-left)
    sy = (target[3]-target[1])/(top-bottom)
    return sx,0,0,sy,target[0]-left*sx,target[1]-bottom*sy


def candidate_placement(rect, bbox, matrix):
    """Propose operands using binary32 appearance bounds and binary64 fitting."""
    target, box, transform, _ = _geometry(rect, bbox, matrix)
    left,bottom,right,top = map(float,box)
    a,b,c,d,e,f = map(float,transform)
    coordinates = [(a*x+c*y+e, b*x+d*y+f) for x in (left,right) for y in (bottom,top)]
    xs,ys = zip(*coordinates)
    raw = (min(xs),min(ys),max(xs),max(ys))
    if not all(math.isfinite(value) for value in raw):
        raise ValueError('Appearance bounds exceed the placement precision.')
    try:
        bounds = tuple(struct.unpack('>f',struct.pack('>f',value))[0] for value in raw)
    except OverflowError as exc:
        raise ValueError('Appearance bounds exceed binary32.') from exc
    operands = _fit(tuple(map(float,target)),bounds)
    if not all(math.isfinite(value) for value in operands):
        raise ValueError('Non-finite placement operands.')
    return tuple(format(value,'.24f').rstrip('0').rstrip('.') or '0' for value in operands)


def verify_placement(rect, bbox, matrix, saved, *, user_unit=1, limit_pt=RESEARCH_BOUND_PT):
    """Check saved numeric operands against the exact fit and return its L1 bound.

    The displacement is affine over the child BBox. Each point lies in the
    convex hull of its four corners, so their maximum L1 displacement bounds
    the entire clipped child appearance in physical PDF points.
    """
    target, _, _, corners = _geometry(rect,bbox,matrix)
    user_unit, limit_pt = _ratio(user_unit), _ratio(limit_pt)
    if len(saved) != 6 or user_unit <= 0 or limit_pt < 0:
        raise ValueError('Invalid placement verification settings.')
    a,b,c,d,e,f = map(_ratio,saved)
    if b or c or a <= 0 or d <= 0:
        raise ValueError('Expected a positive scale and translation.')
    xs,ys = zip(*corners)
    sx,_,_,sy,tx,ty = _fit(target,(min(xs),min(ys),max(xs),max(ys)))
    upper_bound = user_unit * max(abs((a-sx)*x+e-tx)+abs((d-sy)*y+f-ty) for x,y in corners)
    if upper_bound > limit_pt:
        raise ValueError('Saved placement exceeds the study displacement bound.')
    return upper_bound
