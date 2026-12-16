# Known-case review, 19–20 October 2026

Fifteen headlines, read by Pedro on 20 October, to calibrate the codebook before a
full run. This is a review, not an accuracy metric: a label that differs from
Pedro's reading is a codebook disagreement to be resolved, not an error rate.

The headlines are the ones shipped by the slot parser on those two days. The
engines compared: Jev (`pulso-da-capa-3`) and DeepSeek Flash (`articles/deepseek_probe.py`,
batch of 15, thinking off, temperature 0). DeepSeek's labels below are from the run
after the campaign, poll and tone rules were adjusted.

| # | headline | Pedro | Jev | DeepSeek |
|---|---|---|---|---|
| 1 | Governo antecipa pagamento do Bolsa Família | — | sujeito, neutro | sujeito, good |
| 2 | Governo editou aumento do Bolsa Família em um dia e sob sigilo | **bad** | sujeito, neutro | sujeito, bad |
| 3 | Lula diz que entregará autorização para quebrar sigilo | — | sujeito, neutro | sujeito, neutro |
| 4 | Ao TSE, Lula diz que abre sigilos dele e da família | — | sujeito, neutro | sujeito, neutro |
| 5 | Governo admite falta de recursos a partir de 2028 | **bad** | sujeito, neutro | sujeito, bad |
| 6 | PGR é contra pedido de Moraes (Master e INSS) | — | sujeito 0,50, neutro | ausente |
| 7 | Bolsa Família terá regra de transição, diz campanha de Flávio | **não é governo** | sujeito, neutro | ausente |
| 8 | Campanha de Lula pede cassação de chapa de Flávio | **sujeito, neutro** | sujeito, neutro | sujeito, neutro |
| 9 | Lula oferece fim dos sigilos de Janja e Lulinha | **sujeito, good** | sujeito, neutro | sujeito, neutro |
| 10 | BNDES mais enxuto em eventual governo de Flávio | — | mencionado | mencionado |
| 11 | Governo envia milhões de mensagens via WhatsApp | — | sujeito, neutro | sujeito, neutro (tema oscila) |
| 12 | Liderança de Flávio e desgaste de Gonet na sucessão da PGR | — | ausente | ausente |
| 13 | Real Time: Flávio 52% × Lula 48% | **sujeito, neutro** | sujeito, neutro | sujeito, neutro |
| 14 | Chefes das campanhas discutem estratégias | **sujeito, neutro** | sujeito, neutro | sujeito, neutro |
| 15 | Fabiano Lana: o que Flávio e Lula fizeram para atrair indecisos | **sujeito, neutro** | sujeito, negativo | ausente (oscila) |

Judged by Pedro: eight cases. DeepSeek matches six; two are open (9: tone; 15: role).

## What the review settled

- **The campaign counts as government when it is Lula's side.** He is President and
  candidate; his campaign's moves count, a poll or debate pitting him against a rival
  counts, and the rival's campaign alone does not (decided 20 Oct, Pedro).
- **A promise or an offer counts by where it points** (decided 20 Oct, Pedro):
  reporting a positive promise is good for the government, so the offer to open the
  family's records in exchange for the rival's data (case 9) is good. A request or
  filing with no decision stays neutral (case 8).
- **A column counts as a subject when the government is what it is about** (decided
  20 Oct): role and theme are judged like any headline; the tone stays neutral when
  the column only argues, and follows what it reports as having happened (case 15).
- After these two changes DeepSeek matched Pedro on all eight cases he judged.
- **Themes need "elections and campaign" and "social programs"**: 9 of the 15 are
  campaign stories, and Bolsa Família is not economy or Congress.
- **Jev at 0.8** left every bad case neutral except an opinion column; DeepSeek
  matched Pedro on 2 and 5 without a cutoff.
