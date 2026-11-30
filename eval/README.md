# Evaluation: this index vs. law.go.kr KFTC decision search

`compare_law_api.py` sends the same queries to the law.go.kr Open API (KFTC decisions, `target=ftc`) and to this index.

- **law.go.kr, case names:** the default search, and what korean-law-mcp's `search_ftc_decisions` does (it passes only the query; checked in v4.15.25 on 2026-11-26 and again in the repository on 2026-11-30, last change 2026-11-29).
- **law.go.kr, full text:** the same API with `search=2`.
- **This index, fast:** FTS5 prefix match (the default of `search_decisions`).
- **This index, exact:** literal scan of every page with spaces and punctuation removed (`exact=true`).

## Queries

Ten questions a competition lawyer might ask, turned into the words both tools receive.

| No. | Question | Query |
| --- | --- | --- |
| 1 | Cases on family-member independent management and exclusion from a business group | 독립경영, 친족독립경영 |
| 2 | Bid rigging where relevant sales were set at the contract value | 관련매출액 계약금액 |
| 3 | How the arm's-length price was set in undue support cases | 정상가격 부당지원 |
| 4 | Misappropriation of subcontractors' technical data | 기술자료 유용 |
| 5 | Agreements inferred from information exchange | 정보교환 |
| 6 | Tying as abuse of dominance | 끼워팔기 |
| 7 | Leniency revoked or refused | 감면 취소 |
| 8 | Fine reductions for cooperation | 조사 협력 감경 |
| 9 | Structural remedies such as asset sales in mergers | 자산매각 |
| 10 | Criminal referral for false business-group designation data | 지정자료 허위 |

## Results (2026-11-26)

| No. | Query | law.go.kr, case names | law.go.kr, full text | Full-text hits containing the query words (random 20) | This index, fast | This index, exact | Fast recall (fast ∩ exact / exact) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 독립경영 | 0 | 423 | 0/20 | 44 | 83 | 53% |
| 1 | 친족독립경영 | 0 | 59 | 6/20 | 58 | 62 | 94% |
| 2 | 관련매출액 계약금액 | 0 | 1,973 | 7/20 | 773 | 812 | 95% |
| 3 | 정상가격 부당지원 | 0 | 282 | 3/20 | 132 | 141 | 94% |
| 4 | 기술자료 유용 | 0 | 76 | 17/20 | 70 | 73 | 96% |
| 5 | 정보교환 | 0 | 585 | 4/20 | 212 | 276 | 77% |
| 6 | 끼워팔기 | 0 | 12 | 12/12 | 64 | 66 | 97% |
| 7 | 감면 취소 | 0 | 36 | 20/20 | 123 | 144 | 85% |
| 8 | 조사 협력 감경 | 0 | 890 | 20/20 | 1,600 | 1,746 | 92% |
| 9 | 자산매각 | 4 | 114 | 2/20 | 35 | 49 | 71% |
| 10 | 지정자료 허위 | 64 | 234 | 5/20 | 84 | 86 | 98% |

Reading the table

- Case-name search returns 0 for 9 of 11 queries: the words are in the reasoning, not the title.
- law.go.kr full text matches word parts separately (독립경영 as 독립 and 경영), so for 7 of the 11 queries only 0–35% of sampled hits contain the term. Queries that keep the term together (끼워팔기, 감면 취소, 조사 협력 감경) are precise.
- For 8 of the 11 queries this index finds clearly more decisions that contain the term. For 관련매출액 계약금액, 기술자료 유용 and 지정자료 허위 the law.go.kr figure is an estimate from a 20-hit sample (about ±20 percentage points), and the difference is within that error. This index starts in 1981; law.go.kr holds 8,330 KFTC decisions, mostly from 2011. Within the same period this index still has more for some queries (감면 취소 from April 2011: 58 vs. 36).
- A handful of decisions are on law.go.kr but not in the case-system list (for example 의결2025-030, 의결2025-031).
- In a 20-hit sample per query, all 220 fast-search hits of this index contained the query words.
- Fast search misses terms glued inside longer words (친족독립경영, 보유자산매각) and terms written with a space (정보 교환). `exact=true` finds them in about 8 seconds.

Raw results: `results/2026-11-26/` (`law_api_counts.json`, `law_api_precision.json`, `recall_fast_vs_exact.json`, `exact_counts.json`). They were produced by the author's earlier scripts with the same queries and method, so the field names are Korean; `compare_law_api.py` is the cleaned-up version. The table's exact counts come from `exact_counts.json`. `recall_fast_vs_exact.json` removed only whitespace, not punctuation, so three of its literal counts are slightly lower (811, 272, 1,743).

On 2026-11-30 `compare_law_api.py recall` was run on an index built by this repository: all 11 fast counts equal `law_api_counts.json` and all 11 exact counts equal `exact_counts.json` (`results/2026-11-30/recall.json`). `counts` and `precision` could not be re-run that day because the law.go.kr key is tied to the IP address registered for it.

## Running it

```bash
export LAW_OC=<your law.go.kr Open API key>   # https://open.law.go.kr; the key is tied to the IP address you register
python eval/compare_law_api.py counts      # about 25 requests
python eval/compare_law_api.py precision   # a few hundred requests, one per second
python eval/compare_law_api.py recall      # local only
```
