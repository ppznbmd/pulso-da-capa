# Method

How Pulso da Capa turns hourly copies of nine homepages into a weekly number.
This file describes the rules in force. How they got there, with the
measurements behind each change, is in [`docs/journal.md`](docs/journal.md).

## What is measured

The site measures what each portal **chose to show** about the federal
government on its homepage, not what it published. Every portal publishes
hundreds of stories a day; the homepage is the short list the newsroom picks,
and the top of it is where most readers stop.

For every government headline the site records how long it stayed on the
homepage and how high it sat, and whether the fact it reports is bad, neutral
or good news for the government. All portals together give the weekly
**pulse**; the same data, one portal at a time, gives each portal's side
against the others.

## Portals

g1, UOL, CNN Brasil, Metrópoles, R7, Terra, Folha, Estadão and O Globo.

A portal qualifies by one of two public measures, never by its editorial line:

- it is among the ten news portals with the largest weekly online reach in
  Brazil in the Reuters Institute's Digital News Report (2026 edition). Before
  counting to ten, these are taken out: aggregators that republish other
  outlets (Yahoo, MSN), because their homepage is not one newsroom's choice;
  Globo.com, the front door of a group whose news portals are listed on their
  own; and generic entries such as "other regional or local newspaper";
- or it is one of the three national newspapers with the most digital
  subscriptions: Folha, Estadão and O Globo.

Eight of the nine are in the top ten; Estadão enters as a newspaper. Two
portals in the top ten, Band News and Jovem Pan News, are not in the series
yet: each needs a slot rule first. The reach comes from a survey, where gaps of up to 2 points are not
significant, so the last places are close. The report does not show every
outlet, so absence from its list is not proof of a small audience. The list is
a relevant set of outlets, not the whole Brazilian press.

A portal whose extraction only became reliable later enters the series on that
date (`series_from` in `config/portals.json`): g1 on 20 Oct 2026 and Terra on
21 Oct 2026.

## Collection

- Every hour, each homepage is requested logged out, with no cookies, from
  São Paulo, so every copy is the homepage a new visitor sees.
- The desktop and phone versions are both stored exactly as received. Pages
  built by JavaScript (g1, Terra, and Metrópoles as a backup) are also rendered
  in a headless browser.
- A desktop screenshot is kept every three hours, for audit.
- Each copy stands for the time until the next one, capped at twice the
  collection interval. A missing copy is a declared gap, never a zero.

The published numbers use the **desktop** version. The phone pages are kept
because a past homepage cannot be recovered later; which version the site
should show is still open.

## From a page to rows

Each portal has a written slot rule (`slots/<portal>.py`) that reads the page
in the order a reader sees it, top to bottom and left to right within each
band, not in the order the HTML lists it. Every rule was checked against an
annotated screenshot before it went into production.

A row is one of:

| Kind | What it is |
|---|---|
| Main headline | A story the portal gives its own card or heading. Ranked 1, 2, 3… |
| Secondary link | A bullet or related link under a main headline |
| Editorial | An opinion row signed by the paper |
| Column | An opinion row signed by a columnist |

A row keeps the headline and, apart from it, the kicker (the word or name printed
above it). A standfirst, the line of text under a big headline, is not kept: only
some portals print one, and the label reads the same two pieces everywhere.

Side columns ordered by audience ("Mais lidas"), weather, podcasts, games and
sponsored items are stored with their block name but never counted. A story
that appears twice on one page counts once, at the appearance that weighs
most.

## The counted page

Every copy of every portal is counted as the same size: **the first 10 main
headlines, the first 5 secondary links and the first 2 opinion rows**, in
reading order. A portal that prints fewer rows simply has fewer.

Without the cut, one copy of Estadão (25 bullets under its headlines) weighed
half again as much as one of R7 (5 bullets), only because of layout. With it,
every portal sits between 7.2 and 8.4 horas-destaque per hourly copy, so the
numbers compare and add up across portals.

When the rank-10 cut falls inside a row of cards the reader sees as one line,
the whole row counts (a declared **band**).

## The unit: hora-destaque

Each hour a row spends on the counted page earns **horas-destaque**, weighted
by its place:

| Place | Weight per hour |
|---|---|
| Manchete principal and destaques (main 1–3) | 1.0 |
| Chamadas (main 4–10) | 0.5 |
| Editorial | 0.3 |
| Chamadas secundárias (secondary links) | 0.2 |
| Coluna | 0.1 |

One hora-destaque is one hour as a manchete or destaque; two hours as a
chamada, five as a chamada secundária or ten as a column are worth the same.
One story can reach at most 24 horas-destaque in a day and 168 in a week.

Plain time on the page is reported beside it as **horas-simples**, so a reader
who disagrees with the weights can still read the data. The weights and caps
live in `config/weights.json`; changing them recomputes the history without
re-reading a single page. They are a proposal, to be checked against public
scroll data.

## Which headlines are about the government

A language model (DeepSeek Flash) reads **only what the homepage showed: the
headline and its kicker**. No article is read, so the three paywalled portals
are treated like the others, and the label follows the framing the portal
chose. The portal's name is never sent to the model.

A headline is a government story when the federal government is the
**subject of the main fact**:

- the president, vice president, ministers, ministries and the Presidency;
- Congress, courts, Federal Police and parties only when the fact is a
  decision of the government itself;
- the president's campaign, because the candidate in office is the same
  person;
- the president's family when a member is the subject of the fact, private
  life included (the list is in `config/roster.json`, with dates, so the next
  government replaces it).

A rival's setback alone is not a government story. The roster of people has
start and end dates and is redone when a new government takes office.

## Bad, neutral or good for the government

The label says whether the fact the headline reports is bad, neutral or good
news **for the government**. It is not a judgement of the story's quality,
fairness or tone of voice.

- The label follows **what the headline reports as the news**, not a
  programme mentioned in passing. Damaging conduct (secrecy, haste, no
  explanation) is bad even when the subject is a benefit; a delivery or a
  decision is good.
- A promise, an announcement or an offer **counts by where it points**,
  before anything happens.
- Statements that neither promise nor concede anything (an attack on the
  rival, a campaign ad, a filing with no decision) are neutral. So is a poll
  that only reports standings.
- A signed column or editorial that takes a clear position **carries that
  position**; one that weighs both sides is neutral. The model is told when a
  row sat in an opinion slot.
- The model can also answer `mixed` (a good and a bad outcome of comparable
  weight). It is published as neutral; the four-value label is kept, so the
  fold can be undone.

The model also returns the **theme** (economy, social programmes, scandal and
investigation, health, security, foreign affairs, elections and campaign,
congress and politics, other) and the **ministry or minister** at the centre
of the fact.

**Two readings, one headline per call.** Each headline is sent alone, twice.
A field is used only when both readings agree; the rest is reported as
inconclusive hours, never dropped silently. Inside a batch, the same headline
had come back with different labels depending on its neighbours.

The production rules are codebook `pulso-da-capa-5` (`articles/labeler.py`).
Every label stores its model and codebook, and a new codebook writes new
labels beside the old ones. A candidate change is checked first against a
fixed set of 410 headlines (`articles/prompt_check.py`), which reports what
moved beyond the noise between two runs of the same prompt.

## Weekly figures

Weeks run Monday to Sunday, in Brasília time.

- **Government horas-destaque**: summed across the nine portals, so a portal
  that gave the government more of its own page weighs more in the week.
- **Fatia da capa**: the government's horas-destaque over the portal's whole
  counted page, in percent. This is the number compared across portals,
  because it cancels the size of each page.
- **Split by effect**: shares of the government's hours that were bad, neutral
  and good. Tone is never collapsed into a single negativity score.
- **What drove the week**: hours by theme and by ministry.

A week is compared with the previous one only when every portal has at least
90% of the expected hours in both; otherwise the page says the comparison is
not possible. A portal is compared with the **median of the other portals**,
not with a pool that includes itself.

**Portals are told apart over the closed weeks, never on one week.** Each week,
a portal's negative share is set against the median of the other portals', and
the gaps are averaged over every closed week since 19 October, each week
counting the same. A portal is named as having a larger or smaller negative
share only with at least 8 weeks, an average gap of at least 5 points, and a
two-sided t test over the weeks that rejects "no gap" at 5% split over the
portals compared (Bonferroni). For the rest the page says there is no clear
difference. The test treats the weeks as independent, which a story running
across weeks bends.

Both lists of portals, the week's and the one since October, go from the
largest negative share to the smallest and always show the whole split. The
order within one week describes that week and is not a finding.

## Stories across portals

The same fact runs under different headlines and links on each portal. To
count it once, the day's government headlines are paired by shared rare words
and a model judges each pair (`same`, `related`, `different`). Groups are
built around the headline with the most hours, and two groups merge only when
at least two of the pairs judged between them are `same`. A column about a
fact is related to it, never part of it.

A second judge then joins facts that are angles of **one occurrence** (a
debate, a vote, an agreement) published the same day, but keeps consequences
and new developments apart. Each joined fact gets a sentence written by us;
its hours are always counted from the copies of its headlines, so a fact adds
up with its day.

The week's list of most exposed stories uses the same facts, followed from one
day to the next through the links that stayed on the homepages. Two days' facts
are one when the links they share carried at least a third of the hours of either
one. Two facts judged apart on the same day stay apart, and a fact that joined
another does not bring others with it. The sentence is the one of the day with
the most hours. No model is asked in this step, so a fact whose portals all
changed links overnight can still appear twice.

Matching is a floor. The page says where a fact was found, never where it was
absent.

## What the numbers do not say

- **Prominence is not audience.** There are no view, click or scroll data.
- **Bad news is not bad journalism.** The label is about the effect of the
  fact on the government, not about the story's quality.
- **A difference is not proof of bias.** Placement can come from editorial
  choice, audience data or an algorithm; the site shows the difference and
  does not say why.
- **Correlation is not causation.** Exposure drawn next to approval polls is a
  view of the sequence of events.
- **A day is not a trend.** One story can carry a day; direction is read on
  the week.

## Corrections

A published week is a frozen file. A correction writes a new version beside
it, with a line saying what changed, instead of rewriting the old one. The
week in progress is the exception: it is rebuilt every morning and marked as
provisional until Sunday.

## A human check

A separate panel (`calib/`) asks volunteers to rate recent headlines blind,
then shows them the model's label. It exists to review the rules, not to score
the model: the people are not ground truth, and agreement is reported as
concordance, never as accuracy.

## Open questions

- Desktop, phone or both on the site.
- The slot weights, to be checked against public scroll data.
- Tone of fiscal-policy headlines, where "good is what helps the government
  politically" does not settle whether a spending cut reads as discipline or
  as wear. To be settled with more cases, not by tuning the prompt on a few.
- Codebook `pulso-da-capa-6`, which counts a market move blamed on a
  government measure as a government story, is tested and not yet in
  production.
