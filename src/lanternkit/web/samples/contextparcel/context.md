# Task

The total at checkout is a penny off when a discount code is used.

# Code

## checkout.py lines 6–7

Called by order_total.

```python
def basket_subtotal(basket):
    return sum(item["price"] * item["count"] for item in basket)
```

## checkout.py lines 10–16

The task is about this.

```python
def order_total(basket, code=None):
    """What the customer pays at checkout, after any discount code."""
    amount = basket_subtotal(basket)
    if code:
        amount = apply_code(amount, code)
    reserve(basket)
    return amount
```

## discounts.py lines 6–9

The task is about this.

```python
def apply_code(amount, code):
    """Take a percentage off for a known discount code."""
    rate = CODES.get(code.upper(), 0)
    return to_pennies(amount * (1 - rate)) / 100
```

## money.py lines 1–3

Called by apply_code.

```python
def to_pennies(amount):
    # int() cuts the fraction off, so 26.991 and 26.999 both give 2699
    return int(amount * 100)
```

## stock.py lines 4–6

Called by order_total.

```python
def reserve(basket):
    for item in basket:
        LEVELS[item.get("name")] = LEVELS.get(item.get("name"), 0) - item["count"]
```

## test_checkout.py lines 4–5

Tests order_total.

```python
def test_total_without_a_code():
    assert order_total([{"price": 5.0, "count": 2}]) == 10.0
```

## test_money.py lines 4–5

Tests to_pennies.

```python
def test_to_pennies_whole_amounts():
    assert to_pennies(12.0) == 1200
```
