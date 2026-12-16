# DeepSeek on 20 October: first full day

225 headline units passed the keyword filter on 20 October (desktop). All of them
went to DeepSeek Flash in 15 batches of 15, thinking off, temperature 0; the day
was labeled twice to measure stability.

## Funnel

| | count |
|---|---|
| headline units passing the filter | 225 |
| distinct URLs among them | 172 |
| role `subject` | 177 (79%) |
| role `mentioned` | 15 |
| role `absent` | 33 |
| distinct URLs with a government story | 130 |

## Tone of the 177 government stories

good 55 · neutral 81 · bad 38 · mixed 3

## Themes of the 177 government stories

elections and campaign 114 · social programs 20 · scandal and investigation 14 ·
economy 13 · health 6 · security 4 · other 3 · foreign affairs 2 · congress and politics 1

## Ministries

Presidência 105 · none 32 · Desenvolvimento e Assistência Social 16 · Fazenda 8 ·
Saúde 5 · Empreendedorismo 3 · Agricultura e Pecuária 3 · Educação 2 · Cidades 1 ·
Secretaria de Comunicação Social 1

## Agreement between two runs (what the site publishes)

Pedro decided on 20 Oct that a label is published only when two runs agree; the rest
is marked inconclusive. On this day:

| | agreed | share |
|---|---|---|
| role | 215 of 225 | 96% |
| of those, role `subject` | 173 | |
| tone, among the 173 | 168 | 97% |
| theme, among the 173 | 169 | 98% |
| ministry, among the 173 | 145 | 84% |
| all four fields | 179 | 80% |

Government stories with an agreed label: **173**. Agreed tone: neutral 76, good 55,
bad 35, mixed 2. Agreed themes: elections 110, social programs 18, scandal 14,
economy 13, health 5, security 4, other 2, foreign affairs 2, congress 1. Agreed
ministries: Presidência 84, none 22, Desenvolvimento e Assistência Social 16,
Fazenda 8, Saúde 5, Empreendedorismo 3.

## Stability: the same 225, field by field

Identical labels on 179 of 225 (80%). Flips by field:

| field | flips | share |
|---|---|---|
| ministry | 28 | 12% |
| role | 10 | 4.4% |
| tone | 9 | 4% |
| theme | 6 | 3% |

Most ministry flips are Presidência ↔ none, or between a ministry and none.
Among the 177 rows labeled `subject` in the first run: 28 ministry, 7 tone, 6 theme.

## Thinking high: 45 items, twice

Flips: ministry 8, role 4, theme 2, tone 1 (of 45) — no clear gain over thinking
off, at 10 times the price (US$ 0.00043–0.00048 per item against US$ 0.00004) and
3 times the time.

## Cost

| run | items | US$ | per item | per 200/day | per month (~6,000) |
|---|---|---|---|---|---|
| thinking off, 1 run of the day | 225 | 0.0097 | 0.00004 | 0.008 | 0.24 |
| thinking off, 2 runs (the adopted method) | 225 × 2 | 0.0176 | 0.00008 | 0.016 | 0.48 |
| thinking high, 2 runs of 45 | 45 × 2 | 0.041 | 0.00045 | 0.09 | 2.7 |

The system prompt is cached between batches and runs: 22k and 34k of the ~37k prompt
tokens came from cache.


## Re-run with the production module (`articles/labeler.py`)

Later on 20 Oct the probe's pipeline became `articles/labeler.py`, and both days were
run through it by hand, without upload. Same codebook, same prompt text, except that
the date moved from the system prompt to the user message.

| | 19 Oct | 20 Oct |
|---|---|---|
| units passing the filter | 170 | 225 |
| both passes complete | 170 | 225 |
| role agreed | 166 (98%) | 219 (96%) |
| subjects with an agreed role | 133 | 172 |
| tone agreed, of the subjects | 127 (95%) | 165 (96%) |
| theme agreed, of the subjects | 130 (98%) | 170 (99%) |
| ministry agreed, of the subjects | 124 (93%) | 160 (93%) |
| cost, two passes | US$ 0.013 | US$ 0.017 |

Ministry agreed on 93% here against 84% in the morning run over the same 225 units.
Same codebook and temperature; what differed is the batch composition (units are read
in portal order) and the prompt split. That is not evidence that the field got
better: one day, one run, and ministry is still the weakest of the four fields.

## The production run, from the bucket

The Lambda labeled 20 Oct from `silver/`, 245 units (the S3 slot tables are newer than
the local ones the table above was built from), both passes complete, 2 min 13 s,
US$ 0.0189. Agreement: role 235 (96%), tone 185 of 193 (96%), theme 185 (96%),
ministry 155 (80%).

The 93% ministry of the local run was noise on a smaller set. On the larger one the
field is back near the probe's 84%, which is where it was in the morning, and it is
still the weakest of the four.
