# CPPI 주간 리밸런싱 (SPY / BIL)

**[대시보드 보기](https://gajacorea97-lang.github.io/cppi-strategy/)** · [팩트시트 보기](https://gajacorea97-lang.github.io/cppi-strategy/factsheet.html)

SPY(위험자산)와 BIL(초단기 국채)로 운용하는 CPPI(Constant Proportion Portfolio Insurance) 전략입니다.
한국투자증권 KIS Open API로 시세를 받아 매주 주문 수량을 계산하고, 운용 현황을 HTML 대시보드로 만듭니다.

## 운용 규칙

| 항목 | 값 |
|---|---|
| 위험자산 / 안전자산 | SPY / BIL |
| 승수 m | 4 |
| floor | 사이클 시작 NAV의 90% |
| 사이클 | 1개월 (사이클마다 floor 재설정) |
| 리밸런싱 | 매주 마지막 거래일, 전 거래일 종가 기준 |
| 운용 자금 | $40,000 ($10,000씩 4회 투입) |

- cushion = NAV − floor
- SPY 목표 금액 = min(max(m × cushion, 0), NAV), 나머지는 BIL
- 정수 주 단위 주문, 매도 먼저 실행 후 매수
- 비용 반영: 수수료 0.25%, SEC fee, 1틱 슬리피지
- 분배금: 운용사(SSGA) 공식 분배락일·금액 기준, 원천징수 15% 차감 후 분배락일에 미수금으로 반영

## 성과 계산

- 수익률: 시간가중수익률(TWR). 자금 투입 효과를 제외합니다. 금액가중수익률(MWR)도 함께 표시합니다.
- 비교 대상: SPY, BIL, SPY 40 / BIL 60 (매일 리밸런싱), 수정주가 기준
- 상승·하락 포착률, 최대 낙폭, 변동성, 수수료 차감 전 수익률

## 파일

| 파일 | 내용 |
|---|---|
| `weekly_rebalance.ipynb` | 시세 조회 → 주문 수량 계산 → 원장 기록 → 엑셀·대시보드 생성 |
| `dashboard.py` | 대시보드·팩트시트 HTML 생성 (외부 라이브러리 없는 SVG 차트) |
| `첫번째주 CPPI 계산기.py` | 첫 주 수량 계산용 간단 스크립트 |
| `docs/` | GitHub Pages로 공개하는 완성본 HTML |

## 실행 방법

1. 노트북과 같은 폴더에 `.env` 파일을 만들고 본인 KIS Open API 키를 넣습니다.
   ```
   KIS_APP_KEY=발급받은_앱키
   KIS_APP_SECRET=발급받은_시크릿
   ```
   `.env`는 `.gitignore`에 포함되어 저장소에 올라가지 않습니다.
2. `pip install requests numpy pandas python-dotenv openpyxl`
3. `weekly_rebalance.ipynb`를 위에서부터 실행합니다.

운용 원장(`state/`: 자금 투입·체결·분배금·사이클 기록)은 계좌 기록이라 저장소에 포함하지 않았습니다.
그대로 실행하면 이 기록을 찾지 못하므로, 직접 운용에 쓰려면 원장 파일을 새로 만들어야 합니다.
