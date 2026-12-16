# Pulso da Capa

Weekly measurement of how much exposure the federal government gets on the
homepages of nine Brazilian news portals: how many hours each government
story stayed on each homepage, weighted by how high it sat, split into bad,
neutral and good news for the government.

The site, [pulsodacapa.com.br](https://pulsodacapa.com.br), is in Portuguese.
This repository is in English.

## How it works

```
every hour          every night                                         every morning
homepage readers ─▶ slot rules ─▶ headline labels ─▶ weekly figures ─▶ static site
(9 portals)         rows in        government? bad,   hours, shares,     Cloudflare
raw HTML, phone     reading order  neutral, good?     stories matched    Pages
and desktop                        theme, ministry    across portals
```

1. **Readers** save the desktop and phone homepage of each portal every hour,
   exactly as received, on AWS Lambda in São Paulo.
2. **Slot rules**, one per portal, turn each stored page into rows in the
   order a reader sees them: main headlines, secondary links, opinion.
3. **Labels**: a language model reads each headline and its kicker, twice,
   and says whether the government is the subject of the fact and whether the
   fact is bad, neutral or good news for it.
4. **Weekly figures**: each hour a row spends on the page earns
   *horas-destaque*, weighted by its position, on a page cut to the same size
   in every portal. Stories are matched across portals so one fact counts
   once.

The portals: g1, UOL, CNN Brasil, Metrópoles, R7, Terra, Folha, Estadão and
O Globo. Collection started on 19 October 2026.

## Documents

| File | What is in it |
|---|---|
| [`METHOD.md`](METHOD.md) | The rules behind the numbers: what counts, the unit, the labels, what the numbers do not say |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | What runs where, storage layout, alerts, cost, running it locally |
| [`docs/journal.md`](docs/journal.md) | How the project got here, in order, with the measurements behind each decision |
| [`docs/gold-contract.md`](docs/gold-contract.md) | Tables and weekly JSON the calculator writes, and the checks it must pass |
| [`articles/labeler.py`](articles/labeler.py) | The labeler's instructions in production (codebook `pulso-da-capa-5`) |
| `docs/architecture.html` | Drawn system map (open it locally) |
| [`calib/README.md`](calib/README.md) | The human calibration panel |

## Repository layout

| Path | What is there |
|---|---|
| `readers/` | Hourly reader Lambda, its Docker image, collection health summary |
| `slots/` | One slot rule per portal, shared model and layout checks, batch builder |
| `articles/` | Headline table, labeler, prompt regression check |
| `weekly/` | Exposure calculator, figures, story matching, event judge, publishing |
| `tools/` | Daily job, site deploy, reader check, review and debugging helpers |
| `config/` | Portals, weights, government roster, election days |
| `site/` | The static page |
| `calib/` | Calibration panel (Cloudflare Pages, Functions, D1) |
| `infra/` | Terraform |
| `mock/` | The first mock of the page, with invented data |

## Running it

```bash
uv run --with "selectolax,pyarrow,pytest,boto3,requests" python -m pytest -q
```

The tests need no AWS access. Everything else, including deploys, is in
[`ARCHITECTURE.md`](ARCHITECTURE.md#running-locally).

## Contact

contato@pulsodacapa.com.br
