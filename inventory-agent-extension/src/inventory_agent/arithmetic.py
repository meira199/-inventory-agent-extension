"""Pure deterministic Decimal arithmetic; money is displayed with two decimal places."""
from __future__ import annotations
from decimal import Decimal,InvalidOperation,ROUND_CEILING,ROUND_FLOOR,ROUND_HALF_UP,localcontext
from functools import wraps

ZERO=Decimal(0)

def decimal_context(function):
    @wraps(function)
    def wrapped(*args,**kwargs):
        with localcontext() as ctx:
            ctx.prec=40
            ctx.rounding=ROUND_HALF_UP
            return function(*args,**kwargs)
    return wrapped

def dec(value) -> Decimal:
    if isinstance(value,bool): raise ValueError('Boolean is not a numeric value')
    try: result=Decimal(str(value))
    except (InvalidOperation,TypeError,ValueError): raise ValueError('Expected a finite decimal') from None
    if not result.is_finite(): raise ValueError('Expected a finite decimal')
    return result

def positive_int(value) -> int:
    if isinstance(value,bool) or not isinstance(value,int) or value<=0:
        raise ValueError('Quantity must be a positive integer')
    return value

@decimal_context
def money(value) -> str:
    return format(dec(value).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP),'.2f')

def text(value) -> str:
    return format(dec(value),'f')

def ceil_units(value) -> int:
    return int(dec(value).to_integral_value(rounding=ROUND_CEILING))

@decimal_context
def pack_up(value,pack: int) -> int:
    return ceil_units(dec(value)/positive_int(pack))*pack

@decimal_context
def pack_down(value,pack: int) -> int:
    return int((dec(value)/positive_int(pack)).to_integral_value(rounding=ROUND_FLOOR))*pack

@decimal_context
def eoq(annual_demand,ordering_cost,holding_cost) -> Decimal:
    d,s,h=map(dec,(annual_demand,ordering_cost,holding_cost))
    if d<0 or s<0: raise ValueError('Demand and ordering cost must be nonnegative')
    if d==0: return ZERO
    if h<=0: raise ValueError('Holding cost must be positive for nonzero demand')
    return (Decimal(2)*d*s/h).sqrt()
