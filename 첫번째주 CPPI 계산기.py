from decimal import Decimal

# ── 입력값 ───────────────────────────────
spy_price = Decimal("733.00")   # 목요일 SPY 종가
bil_price = Decimal("91.43")    # 목요일 BIL 종가
spy_qty = 0                     # 현재 SPY 보유 수량
bil_qty = 0                     # 현재 BIL 보유 수량
cash = Decimal("10000.00")      # 현재 계좌 현금
floor = Decimal("9000.00")      # 첫 주: 실제 입금액 $10,000 × 90%
multiplier = Decimal("4")
# ────────────────────────────────────────

nav = spy_qty * spy_price + bil_qty * bil_price + cash
cushion = nav - floor

# SPY 목표금액은 0 이상, 전체 NAV 이하로 제한
spy_budget = min(nav, max(Decimal("0"), cushion * multiplier))
target_spy = int(spy_budget // spy_price)

# SPY를 정수 수량으로 맞춘 뒤 남는 금액으로 BIL 수량 계산
remaining = nav - target_spy * spy_price
target_bil = int(remaining // bil_price)
cash_after = remaining - target_bil * bil_price

print(f"NAV ${nav:,.2f} | Floor ${floor:,.2f} | Cushion ${cushion:,.2f}")
print(f"SPY 목표금액 ${spy_budget:,.2f} | BIL 매수 가능액 ${remaining:,.2f}")

for ticker, current, target in [
    ("SPY", spy_qty, target_spy),
    ("BIL", bil_qty, target_bil),
]:
    change = target - current
    order = "유지" if change == 0 else f"{abs(change)}주 {'매수' if change > 0 else '매도'}"
    print(f"{ticker}: {order} (현재 {current}주 → 목표 {target}주)")

print(f"예상 잔여 현금 ${cash_after:,.2f}")