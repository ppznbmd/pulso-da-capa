# Journal

How Pulso da Capa was built, in the order it happened, with what was measured
before each decision. The rules as they stand today are in
[`METHOD.md`](../METHOD.md) and [`ARCHITECTURE.md`](../ARCHITECTURE.md); this
file is for anyone who wants to see why they look the way they do.

Dates are 2026. Numbers are the ones measured at the time and are not updated.

---

## 19 October: collection first

The second round of the presidential election was six days away, and a
homepage that nobody saves is lost for good: the Wayback Machine keeps g1 one
to six times a day and the other portals far less. So collection started
before anything else was designed. By 19:40 UTC nine Lambdas were saving the
raw desktop and phone homepages every 20 minutes, plus a full-page screenshot.
The first run of that evening was lost to a scheduler bug.

Two things were settled the same day:

- **Position is what the reader sees**, not the order of the HTML. On g1 the
  code lists a "top" group first (two light stories and a sponsored one), but
  the screen leads with a Bolsa Família headline from the feed: slot 1 on
  screen, slot 4 in the code.
- **The phone page is kept from day one**, even though the rules would be
  written for desktop first. g1, UOL, Terra and O Globo send different HTML to
  phones; the other five only rearrange the same HTML, so for them only the
  screenshot shows the difference.

**Lesson of the night.** Renaming the project's AWS resources, the first
attempt put "pause collection" and the rename in a single `terraform apply`.
Terraform applies the whole plan: the readers were destroyed, their
replacements could not be created while the old bucket still held data, and
collection was down for one 20-minute cycle. Since then, collection is paused
on its own before any rename, and no apply that replaces a resource holding
data runs unattended.

## 20 October: slot rules and the first labels

- **Hourly, not every 20 minutes**, for cost, from 03:00 UTC. In the hourly
  Wayback copies of g1 the top 3 gained 0.8 new stories an hour and the top 10
  gained 2.3, so weekly totals move little; the time a story enters or leaves
  becomes coarser.
- **Slot rules for the nine portals**, each one shown on an annotated
  screenshot before approval. The generic rule they replaced had put "Acessar
  Central do Assinante" at rank 1 on Terra, menu and login links at 1 and 2 on
  UOL, and the first item of a voting carousel as R7's main headline.
- **Terra is rendered in a browser**: its raw page carried 108 links against
  891 after rendering.
- **Side columns and widgets stay out** of the rows ("Mais lidas" is ordered
  by audience, not by the newsroom). **Page order and main rank are
  separate**: bullets under a headline count at a lower weight and do not use
  up a rank.
- **The model reads only the headline and kicker**, never the article, and is
  never told the portal. An earlier model (TypeSafe Jev) left most bad news
  neutral at its confidence cutoff; DeepSeek Flash took over.
- **A rival's setback alone is not good news for the government.**
- First labeler run: 245 headlines labelled twice in 2 minutes for US$ 0.019.

## 21 October: the unit and the counted page

- **One headline per call.** The labeler had sent batches of 15, twice. The
  same headline, called six times inside a batch, came back neutral three
  times, good twice and bad once; alone, six times neutral. The two passes
  were the same request sent twice, so they agreed by construction. Since
  then each headline goes alone, and the two passes measure only the model
  server's own noise.
- **The tone follows what the headline reports as the news** (codebook 4).
  Placed at the top of the instructions, that rule turned a poll that only
  reported standings negative six times out of six; placed at the end, with a
  sentence limiting its scope, it did not.
- **The counted page.** Capacity ran from 7.5 to 12.7 weighted hours per copy,
  mostly because Estadão hangs 25 bullets under its headlines and R7 hangs 5.
  Cutting every copy to 10 headlines, 5 links and 2 opinion rows put every
  portal between 7.2 and 8.4. A per-portal correction factor was rejected: it
  would equalise with a constant the site cannot show.
- **`mixed` counts as neutral**, after 6 of 316 agreed government labels came
  back mixed. The four-value label is kept.
- **Campaign stories count**: the candidate is the president. In week 1 they
  were 64% of the government's hours and read 12% negative, against 48% for
  the government's own acts.
- The weekly calculator, the first private page and the calibration panel were
  built the same day. Until then the page existed only as a mock with invented
  data. The site went to Cloudflare Pages because AWS never granted the
  account verification CloudFront needs.

## 22 October: a day of review decisions

A review of the method, the code and the page produced a list of decisions,
taken one at a time:

- **Every headline goes to the labeler.** The keyword prefilter existed to
  save money, and its misses were not random: on 19–21 Oct it dropped about 47
  weighted hours of stories on the president's son and brother, almost all bad
  for the government. Labelling everything costs about US$ 7 a month.
- **The president's family counts** when a member is the subject of the fact.
- **Opinion carries tone.** Under the old rule ("a column that argues is
  neutral") Estadão's lead columns came back bad while columns as clear on
  other portals came back neutral.
- **A promise counts by where it points**; attacks on the rival and campaign
  ads with no promise stay neutral (codebook 5).
- **Aggregation stays a sum**, with a guard: weeks are compared only when
  every portal has at least 90% of its hours in both.
- **A portal is ranked only with a base and an interval.** In week 1,
  Estadão's 71% negative cleared every other portal; the middle of the table
  was noise.
- **No word "tom" on the site**: in Portuguese it names the voice of the text
  and invites the reading "the portal wrote it negatively, so it is biased".
  The site says "por efeito para o governo".
- **Units named**: hora-destaque and horas-simples.
- AWS Comprehend was tried as a cheaper labeler and dropped: it called all 31
  test headlines neutral and cost about twice as much.
- Two silent leaks were fixed: a label join on the exact headline lost every
  accent or spacing variant (99.7 weighted hours of week 1), and rows where the
  two readings split on the role vanished without being counted.
- **A daily refresh**: the week in progress is rebuilt every morning and
  marked provisional until Sunday.

## 23 October: the debate night

During the TV debate four portals put breaking-news or liveblog templates at
the top of the page while keeping dozens of stories below. The total-slot
threshold stayed green while the top of the page broke. The four rules were
fixed that night, and every copy now goes through a layout check that fails
the build when a heading sits above rank 1 without becoming a row.

The site got an invitation to the calibration panel: after 30 seconds, a small
card readers can close for good. Ratings that come through it are analysed
apart, because those readers may have just seen the model's label.

## 26–28 October: the fact of the day

- **Story matching goes live** (27 Oct). Joining every `same` pair chained a
  day with one dominant subject into a single fact: on 24 Oct, 93 headlines on
  the debate, the last rallies, the minimum wage and the polls became one
  fact. Groups are now built as stars around the headline with the most hours
  and merged only on two agreeing pairs. Two cheaper variants were measured and
  dropped because they halved the top fact on two days.
- **The event judge** (28 Oct) joins facts that are angles of one occurrence.
  On election night the matching had split the result into the speech, the map
  of the vote, the analyses and the turnaround, and the market's reaction came
  out as the news of the day. With the judge, the day's fact is the
  reelection.
- **Each step needs the one before it.** If matching or the judge fails, the
  page stays as it was and an alarm fires, instead of publishing a day without
  facts.
- **Cost cut.** At US$ 35 a month, the largest single item was CloudWatch
  metrics nobody read (54 series, about US$ 16). They became log lines; alarms
  went from 27 to 16 plus one composite. Screenshots became desktop-only,
  capped at 2,500 px, stored in Glacier Instant Retrieval.

## 8–9 November: cutting the page down

- **"Manchetes do dia" lists facts, not links.** On 7 Nov the news of the day
  was spread over six portals with a different link each, none above 3 hours,
  so no single link reached the top 8.
- **The week page cut to three blocks** after a reader called it bloated, with
  confusing charts: the lead, the most exposed stories and what drove the
  week. The day tab got the same treatment. The quick primer lost its box and
  numbered steps because it read as machine-generated.
- **The status bar saying "Corrigida em…" left the page**: it told the reader
  something changed without saying what. Corrections stay in the published
  log.

## 16–19 November: checking a prompt before it ships

- A review of the 60 most exposed headlines of 11–17 Nov raised market news:
  "Dólar salta… com 'plano Moretti' no radar" read as government, and codebook
  5 did not count it. **Codebook 6** counts a market move the headline blames
  on a government measure. It passed its 17 hand cases, and still moved 3% to
  5% of one day's government headlines outside market news, against 1%
  between two runs of the same prompt.
- That led to **`articles/prompt_check.py`**: 410 fixed headlines, labelled
  twice with the current prompt and once with the candidate, reporting noise,
  changes and departures from reviewed cases, for about US$ 0.09. Any sentence
  added to a prompt moves some borderline answers; the check shows which
  before a decision. Codebook 6 is not in production yet.
- **Alarms and secrets.** The nine per-portal alarms pushed the account past
  the free tier, so the readers are now checked from their own run records
  every three hours. The four keys moved from Secrets Manager to SSM Parameter
  Store, which is free.
- **A tool for any period of days** (`tools/period_report.py`), for reports
  whose weeks do not start on Monday.

## 24–25 November: public

- Waiting for the network to go quiet cost each rendered reader a full 10
  seconds on pages with ads. A local test showed g1 identical with no wait and
  Terra needing 3 seconds; the change saves about 90k GB-seconds of Lambda a
  month.
- **The site opened to search engines on `pulsodacapa.com.br`** (25 Nov). The
  page shows only headlines, links, positions and hours, all already public on
  the portals.

### What the site was before 25 November

From 21 October to 25 November the site was **private**. It ran the same code
and the same data as today, but at a Cloudflare address
(`pulso-da-capa.pages.dev`, then `pulsodacapa.pages.dev` from 22 October),
not at the domain. It had no login: anyone with the link could open it. It
told search engines to stay away (`noindex` on every response and a
`robots.txt` that disallowed everything), so it could not be found by search,
and the link was passed by hand to a few people.

The point of that phase was to get the numbers stable before anyone could find
them: a month of real weeks, the review decisions of 22 October, the
corrections logged when a rule changed. The page itself changed a lot along
the way, from the first version with a series chart, a seven-day strip and
explanation boxes on every block, to the three-block week of 9 November.

Opening it meant pointing the domain at the same Cloudflare project, letting
`robots.txt` allow crawlers, and keeping `noindex` only on the `pages.dev`
addresses, so search engines index the domain alone.

## December

- Visits are counted with Cloudflare Web Analytics, a cookie-less beacon. The
  edge counters were mostly crawlers and scanners (one made 2,451 requests in
  a day), so they say nothing about readers.
- **The event judge stays on Jev 1.14** (17 Dec). Jev 1.16 came out on 16 Dec
  with a guaranteed 24-month life. Replaying the 2,280 stored pairs of 12 days
  on it (US$ 0.05, one run): same choice on 83%, and it fixes both known
  errors (the Datafolha facts in the Real Time poll, 0.80 → 0.01; AtlasIntel,
  0.70 → 0.33), but it adds new joins (debate strategy with "STF aguarda
  virada", 0.88; public-accounts promises with election day, which went from 5
  to 13 facts). Those sit above any cut-off, so moving needs criteria rewritten
  for 1.16 and a new hand check, to be done when 1.14 gets a retirement notice.
- **UOL's headline is read apart from what surrounds it** (23 Dec, slot rule 3).
  The rule took the whole link as one string and glued the kicker and the
  standfirst to the title ("EXCLUSIVOLula convida...", "...equipe na
  FazendaExpectativa é que..."). In ten published weeks only UOL had it, on about
  70 of 536 headlines. The kicker now has its own field and the standfirst is
  dropped, as on the other portals. On two real pages no position, weight or link
  changed.
- **The week's list groups by fact** (23 Dec). It still had one row per link while
  the day tab already had facts, so the MDB's ministries of 21 Dec took five of
  the first nine places. The days' facts are now joined through shared links: that
  fact became one row of 82.3 h on eight portals. The cut of a third of the hours
  was read on the ten published weeks: against a half it adds 12 joins, most of
  them one vote or package seen on two days, two or three of them loose. A model
  judging pairs across days was left out until the floor proves too low.
- Both start with the week of 21 Dec; the weeks frozen before it stay as they
  were published.
- **The calibration panel reads the production codebook** (23 Dec). It took the
  highest number in the bucket, so the two test days of codebook 6 held it on
  17 and 18 Nov for five weeks. It now takes the labeler's own codebook. New
  items come only from the two days it draws from: adding every missed day
  would have grown the pool from 2,990 to about 5,200 headlines, all read on
  each request.
- **Gazeta do Povo is collected outside the series** (24 Dec). The nine portals
  have no outlet with a declared conservative line. It goes in a separate
  `collect_only` list that only the readers and their health checks read: the
  pulse is a sum over portals, so a tenth one would raise it by itself. The raw
  page came with 19 of 121 headings empty and 119 own links against 219 in the
  browser, so it is rendered; waiting 5 s for the network filled no more.
  Entering the series needs a slot rule and a written criterion, since the
  current one is audience.
- **Gazeta do Povo is scrolled to the end** (24 Dec). In its first 8 hours the
  phone copy always missed a block of 4 headings (the scroll stopped at 30,000
  px of a page of about 40,000) and the desktop copy missed another block
  twice. With a wait of up to 3 s and small steps to the bottom, 6 test runs
  gave 6 full phone copies and 5 full desktop ones; in the sixth the page never
  asked for the blocks' data, which scrolling does not fix. The 19 headings
  empty in the raw page are the four blocks filled by Cxense, an automatic
  recommendation service: a slot rule has to decide whether they count as the
  newsroom's choice.
- **Deploys move to a pipeline** (24 Dec). Deploys depend on one
  laptop. CodePipeline, chosen over GitHub Actions because the logs of a public
  repository are public and a plan shows the account. No human approval, since
  one reader is a weak guard: the plan goes through only if it swaps Lambda
  images, and the role can change nothing else. The first run failed on Node 20
  (the panel test needs `node:sqlite`); the second moved all 15 Lambdas.
- **Old versions of the raw layer are to be kept** (24 Dec). The lifecycle
  rule expired every non-current version after 3 days, so a page overwritten by
  mistake was gone by the fourth. The expiry now covers `silver/` and `gold/`
  only.
- **The page waits for its numbers** (24 Dec). Titles were drawn before the data
  and then pushed down: a layout shift of 0.63 on a phone and 0.33 on a desktop,
  one load each, where 0.1 is the usual limit. The content now shows once the
  data is in. A portal's whole row opens its page, a fact's row says how many
  portals ran it (the names are behind the click), and on wide screens the
  explanations run in columns instead of leaving the right half empty.
- **A manual apply keeps the running image** (24 Dec). The digest lived in a
  versioned file that the pipeline does not update, so applying a schedule
  change by hand would have put all 15 Lambdas back on an old image. It is now
  read from AWS when none is given.
- **Site text and marks trimmed** (24 Dec). Tabular figures widened the decimal
  comma ("82 , 3 h"), so they stay only where values are whole. The glossary
  keeps the four places on the homepage, since the steps already define the
  rest. An open week reads "em andamento" on every page.
- **Portals are compared over the closed weeks** (24 Dec). The one-week rule
  asked a portal's interval to clear all eight others and named nobody in nine
  weeks, while Estadão and Folha sat above the median of the others in 9 of 9.
  Averaged over the weeks, four stand apart: Estadão +21 points, Folha +8, g1
  -7, R7 -10. The same four come out without the position weights; g1 is the
  weakest and drops out without the first, partial week. Shuffling the portals'
  names within each week, the test names someone in about 3% of the draws. The rule was
  chosen after looking at these weeks, so the ones ahead are its real test.
- **A switch, not a block** (24 Dec). The Portais tab shows the same list for
  the week or since October, instead of a second block above it. Both go from
  the largest negative share down; the old order, by government hours, was not
  stated and nobody could read it.
- **The list speaks for itself** (24 Dec). The sentence above the portals'
  list, naming who stood apart, read a simple table back to the reader. It
  moved to "Como ler", which says between whom the order may be chance. The
  view's label gains the year once the year turns.
- **Portals qualify by a public ranking** (24 Dec). "Largest by audience" named
  no source. The rule is now the ten largest in weekly online reach in the
  Reuters Digital News Report 2026, plus the three newspapers with the most
  digital subscriptions. The nine all qualify, Estadão (not in the report's
  online list) as a newspaper. Band News (12%) and Jovem Pan News (10%)
  qualify and are not collected yet; BBC News, at 9%, is just below the cut.
  Gazeta do Povo is not in the list, so it stays collected outside the series.
  Semrush and Comscore order the portals differently and do not separate g1, O
  Globo and Folha. Band's homepage answered a plain request with 403.
- **A reader for Jovem Pan is ready** (24 Dec), outside the series like Gazeta
  do Povo. On one day's test the browser showed no story that the raw page
  lacked (47 stories, on desktop and phone), so it is not rendered. The site
  sends the same HTML to both. Of its 211 own links, 164 are menus and 128 of
  those are radio affiliates, always there: the health floor is 185, because a
  lower one could pass a page with no news. To be reviewed after the first days.
- **The morning pool refresh reads two days, not all of them** (26 Dec). Since
  the codebook fix it read all 68 labelled days and took about 190 s of the
  daily job's 280 s, growing with the square of the history. It now reads the
  days the panel draws from: 3 s on a dry run. Replayed over five days, it drew
  more headlines (18 to 34 a day that the full read left out, against 0 to 15
  the other way): the full read keeps one item per group of headlines, and its
  groups are loose.
