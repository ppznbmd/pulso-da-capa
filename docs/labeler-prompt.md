# Labeler prompt (`pulso-da-capa-3`, retired)

> Historical. This is the prompt of the first labeler, retired on 20–21 October
> 2026. The prompt in production is in `articles/labeler.py`; the rules it
> applies are summarised in `METHOD.md`.

What `articles/label.py` sends to Jev, verbatim, and how the answers become the
fields the site uses. Source of truth is the code (`articles/label.py`); this
page is for reading and for the method page later.

## Call

- `POST https://api.typesafe.ai/v1/systemone`
- `model: jev-latest`
- body: `{"model": ..., "state": {...}, "questions": {...}}`
- key: `TYPESAFE_API_KEY` (environment, or the g1 study's `.env` as a local fallback)

The state carries what the homepage showed, and nothing else: no article text,
no section, no URL, and **no portal** (decided 20 Oct: the label must follow the
text, not the brand, otherwise a portal's bias could leak into its own labels).
It also carries `governo_em_exercicio`: the people in office on the headline's
date, from the roster's `inicio`/`fim`. The model does not have to know who the
ministers were in October 2026, and a headline that names only a minister can
still be recognised. Each ministry option names its minister on that date. The four questions are answered in one call; the government
is named from `config/roster.json` (`governo.identidade`), and the ministry
choices come from the `pasta` of each person in `governo.pessoas`.

## Payload, exactly as sent (example: PGR × Mendonça, 19 Oct)

```json
{
  "model": "jev-latest",
  "state": {
    "data": "2026-10-19",
    "manchete": "PGR é contra pedido de Moraes para investigar Mendonça nos casos Master e INSS",
    "chapeu": "Brasília",
    "governo_em_exercicio": [
      "Luiz Inácio Lula da Silva — President",
      "Rosângela da Silva (Janja) — First Lady",
      "Geraldo Alckmin — Vice President",
      "André de Paula — Minister of Agriculture and Livestock",
      "Vladimir Lima — Minister of Cities",
      "Luciana Santos — Minister of Science, Technology and Innovation",
      "Frederico Siqueira — Minister of Communications",
      "Margareth Menezes — Minister of Culture",
      "José Múcio — Minister of Defence",
      "Fernanda Machiaveli — Minister of Agrarian Development",
      "Márcio Elias Rosa — Minister of Development, Industry, Trade and Services",
      "Wellington Dias — Minister of Social Development and Assistance (Bolsa Família)",
      "Janine Mello — Minister of Human Rights and Citizenship",
      "Leonardo Barchini — Minister of Education",
      "Paulo Henrique Pereira — Minister of Entrepreneurship (small business)",
      "Paulo Henrique Perna Cordeiro — Minister of Sport",
      "Dario Durigan — Minister of Finance",
      "Esther Dweck — Minister of Management and Innovation (public administration)",
      "Rachel Barros de Oliveira — Minister of Racial Equality",
      "Waldez Góes — Minister of Integration and Regional Development",
      "Wellington César Lima e Silva — Minister of Justice and Public Security (the Federal Police answers to it)",
      "João Paulo Capobianco — Minister of Environment and Climate Change",
      "Alexandre Silveira — Minister of Mines and Energy",
      "Márcia Lopes — Minister of Women",
      "Rivetla Edipo Cruz — Minister of Fishing and Aquaculture",
      "Bruno Moretti — Minister of Planning and Budget",
      "Tomé Franca — Minister of Ports and Airports",
      "Eloy Terena — Minister of Indigenous Peoples",
      "Wolney Queiroz — Minister of Social Security (pensions and INSS)",
      "Mauro Vieira — Minister of Foreign Affairs",
      "Alexandre Padilha — Minister of Health (SUS)",
      "Luiz Marinho — Minister of Labour and Employment",
      "George Santoro — Minister of Transport",
      "Gustavo Feliciano — Minister of Tourism",
      "Miriam Belchior — head of the Civil House (Presidency)",
      "Marcos Antonio Amaro dos Santos — head of the Institutional Security Cabinet (Presidency)",
      "Guilherme Boulos — head of the General Secretariat of the Presidency (relations with social movements)",
      "Sidônio Palmeira — head of the Social Communication Secretariat (government communication)",
      "José Guimarães — head of the Institutional Relations Secretariat (relations with Congress and parties)"
    ]
  },
  "questions": {
    "papel_governo": {
      "type": "choice",
      "instructions": "This is a headline as it appeared on a Brazilian news portal's homepage (`manchete`), with its kicker (`chapeu`). The people in office on that date are listed in `governo_em_exercicio`. What is the role of the Lula federal government — the President, the Vice President and the ministers — in the main fact? Judge the main fact the headline reports, not every name in it. Federal agencies and state companies count when the fact is about how the government runs them; the Central Bank, the PGR, the STF and Congress do not count by themselves.",
      "criteria": {
        "subject": {
          "what": "A member of the government, or the government as an institution, is a subject of the main fact: it acts, decides, delivers, loses, is investigated or accused, or is directly affected by what happened.",
          "examples": [
            "A ministry signs a contract",
            "The President vetoes a bill",
            "A minister is accused of taking bribes",
            "A scandal at the INSS, because the federal government runs it"
          ],
          "not_for": "A fact whose main actor is the STF, the PGR, Congress, the Central Bank or a state government, even when a minister comments on it; a setback for the opposition."
        },
        "mentioned": {
          "what": "The government appears only in the background: one name in a list or poll, a quote about something else, a passing reference. It is not what the news is about.",
          "examples": [
            "A poll listing Lula and Flávio among other names",
            "A state election story that mentions federal support in passing"
          ],
          "not_for": "The government acting, deciding or being directly hit by the fact."
        },
        "absent": {
          "what": "The government does not appear at all."
        }
      }
    },
    "valencia_governo": {
      "type": "choice",
      "instructions": "Suppose the Lula federal government is a subject of the main fact. Judging only what the headline reports as having already happened or been decided — not the wording, and not what quoted sources say — how does this fact change the government's situation? A statement, a plan or a promise is neutral until something happens.",
      "criteria": {
        "good": "A concrete outcome that improves the government's situation: a win, a delivery that happened, a favorable decision, an endorsement, a poll showing the government or its candidate going UP.",
        "bad": "A concrete outcome that worsens the government's situation: a defeat, an investigation step, a charge or conviction, a scandal revealed, losing support, a poll showing the government or its candidate going DOWN.",
        "mixed": "Concrete good and bad outcomes, with comparable weight.",
        "neutral": "No concrete outcome: the government's own statements, plans, positions, negotiations, agenda or service information; an analysis or explainer; a poll that only shows the standings without movement."
      }
    },
    "tema": {
      "type": "choice",
      "instructions": "Which theme does the headline belong to?",
      "criteria": {
        "economy": "Economy, fiscal policy, jobs, inflation, interest rates, state companies.",
        "scandal and investigation": {
          "what": "Corruption, police operations and raids, investigations, accusations, charges, trials.",
          "examples": [
            "A Federal Police operation at a ministry",
            "A plea bargain naming a minister"
          ],
          "not_for": "A CPI or congressional hearing, which is Congress and politics."
        },
        "health": "Health policy, SUS, diseases, vaccines, hospitals.",
        "security": {
          "what": "Public security policy, crime and violence figures, the security plan or the security ministry's measures.",
          "not_for": "An investigation into specific people or institutions, even by the police: that is scandal and investigation."
        },
        "foreign affairs": "Other countries, diplomacy, trade deals, borders, international summits.",
        "Congress and politics": {
          "what": "Congress, parties, elections, the campaign, political alliances, nominations, CPIs and congressional hearings.",
          "examples": [
            "A vote on a bill",
            "A CPI hearing",
            "A poll on the presidential race"
          ],
          "not_for": "A police operation, even when a CPI is following it: that is scandal and investigation."
        },
        "other": "None of the above."
      }
    },
    "ministerio": {
      "type": "choice",
      "instructions": "Which ministry or minister is at the center of the fact? Each option names the ministry and the minister in office on this date. Choose 'Presidência' when the President himself is at the center, and 'none' when no single ministry is.",
      "criteria": {
        "Agricultura e Pecuária": {
          "what": "Ministry of Agriculture and Livestock",
          "minister_on_this_date": "André de Paula"
        },
        "Cidades": {
          "what": "Ministry of Cities",
          "minister_on_this_date": "Vladimir Lima"
        },
        "Ciência, Tecnologia e Inovação": {
          "what": "Ministry of Science, Technology and Innovation",
          "minister_on_this_date": "Luciana Santos"
        },
        "Comunicações": {
          "what": "Ministry of Communications",
          "minister_on_this_date": "Frederico Siqueira"
        },
        "Cultura": {
          "what": "Ministry of Culture",
          "minister_on_this_date": "Margareth Menezes"
        },
        "Defesa": {
          "what": "Ministry of Defence",
          "minister_on_this_date": "José Múcio"
        },
        "Desenvolvimento Agrário": {
          "what": "Ministry of Agrarian Development",
          "minister_on_this_date": "Fernanda Machiaveli"
        },
        "Desenvolvimento, Indústria, Comércio e Serviços": {
          "what": "Ministry of Development, Industry, Trade and Services",
          "minister_on_this_date": "Márcio Elias Rosa"
        },
        "Desenvolvimento e Assistência Social": {
          "what": "Ministry of Social Development and Assistance (Bolsa Família)",
          "minister_on_this_date": "Wellington Dias"
        },
        "Direitos Humanos e Cidadania": {
          "what": "Ministry of Human Rights and Citizenship",
          "minister_on_this_date": "Janine Mello"
        },
        "Educação": {
          "what": "Ministry of Education",
          "minister_on_this_date": "Leonardo Barchini"
        },
        "Empreendedorismo": {
          "what": "Ministry of Entrepreneurship (small business)",
          "minister_on_this_date": "Paulo Henrique Pereira"
        },
        "Esporte": {
          "what": "Ministry of Sport",
          "minister_on_this_date": "Paulo Henrique Perna Cordeiro"
        },
        "Fazenda": {
          "what": "Ministry of Finance",
          "minister_on_this_date": "Dario Durigan"
        },
        "Gestão e Inovação": {
          "what": "Ministry of Management and Innovation (public administration)",
          "minister_on_this_date": "Esther Dweck"
        },
        "Igualdade Racial": {
          "what": "Ministry of Racial Equality",
          "minister_on_this_date": "Rachel Barros de Oliveira"
        },
        "Integração e Desenvolvimento Regional": {
          "what": "Ministry of Integration and Regional Development",
          "minister_on_this_date": "Waldez Góes"
        },
        "Justiça e Segurança Pública": {
          "what": "Ministry of Justice and Public Security (the Federal Police answers to it)",
          "minister_on_this_date": "Wellington César Lima e Silva"
        },
        "Meio Ambiente e Mudança do Clima": {
          "what": "Ministry of Environment and Climate Change",
          "minister_on_this_date": "João Paulo Capobianco"
        },
        "Minas e Energia": {
          "what": "Ministry of Mines and Energy",
          "minister_on_this_date": "Alexandre Silveira"
        },
        "Mulheres": {
          "what": "Ministry of Women",
          "minister_on_this_date": "Márcia Lopes"
        },
        "Pesca e Aquicultura": {
          "what": "Ministry of Fishing and Aquaculture",
          "minister_on_this_date": "Rivetla Edipo Cruz"
        },
        "Planejamento e Orçamento": {
          "what": "Ministry of Planning and Budget",
          "minister_on_this_date": "Bruno Moretti"
        },
        "Portos e Aeroportos": {
          "what": "Ministry of Ports and Airports",
          "minister_on_this_date": "Tomé Franca"
        },
        "Povos Indígenas": {
          "what": "Ministry of Indigenous Peoples",
          "minister_on_this_date": "Eloy Terena"
        },
        "Previdência Social": {
          "what": "Ministry of Social Security (pensions and INSS)",
          "minister_on_this_date": "Wolney Queiroz"
        },
        "Relações Exteriores": {
          "what": "Ministry of Foreign Affairs",
          "minister_on_this_date": "Mauro Vieira"
        },
        "Saúde": {
          "what": "Ministry of Health (SUS)",
          "minister_on_this_date": "Alexandre Padilha"
        },
        "Trabalho e Emprego": {
          "what": "Ministry of Labour and Employment",
          "minister_on_this_date": "Luiz Marinho"
        },
        "Transportes": {
          "what": "Ministry of Transport",
          "minister_on_this_date": "George Santoro"
        },
        "Turismo": {
          "what": "Ministry of Tourism",
          "minister_on_this_date": "Gustavo Feliciano"
        },
        "Casa Civil": {
          "what": "Civil House (Presidency) — the President's chief of staff, who coordinates the ministries and the government's legislative agenda",
          "minister_on_this_date": "Miriam Belchior"
        },
        "Gabinete de Segurança Institucional": {
          "what": "Institutional Security Cabinet (Presidency) — the President's own security and intelligence",
          "minister_on_this_date": "Marcos Antonio Amaro dos Santos"
        },
        "Secretaria-Geral da Presidência": {
          "what": "General Secretariat of the Presidency (relations with social movements) — relations with social movements and civil society",
          "minister_on_this_date": "Guilherme Boulos"
        },
        "Secretaria de Comunicação Social": {
          "what": "Social Communication Secretariat (government communication)",
          "minister_on_this_date": "Sidônio Palmeira"
        },
        "Secretaria de Relações Institucionais": {
          "what": "Institutional Relations Secretariat (relations with Congress and parties) — relations with Congress and political parties",
          "minister_on_this_date": "José Guimarães"
        },
        "Presidência": {
          "what": "the President himself: his own acts, statements, decisions and personal conduct",
          "not_for": "a ministry's action, even when the President comments on it"
        },
        "none": {
          "what": "No single ministry is at the center: Congress, the courts, the campaign, or several ministries at once"
        }
      }
    }
  }
}
```

## Answers to fields

- `role`: the choice of `papel_governo` (`subject`, `mentioned`, `absent`).
- `government_story`: `role == subject` **and** `probabilities.subject >= 0.5`.
- `tone`: only when `government_story`; `negative` if `probabilities.bad >= 0.8`,
  `positive` if `probabilities.good >= 0.8`, otherwise `neutral`. `mixed` never
  becomes a tone: it stays in the stored answers.
- `theme`, `ministry`: the top choice, with the full probability vector kept in
  the `answers` column.
- Every row stores `model`, `codebook_version`, `labeled_at` and the raw
  `answers` JSON, so a label can be traced to the exact response.

## Changing the government

The 2026 roster is `config/roster.json`. For a new government:

1. Edit `governo.identidade` (`nome`, `presidente`, `vice_presidente`). The role
   and tone questions are built from this block, so the wording follows the
   config.
2. Add the new ministers to `governo.pessoas` with `nome`, `pasta`, `inicio`,
   `slug`. Do not delete the old ones: give them `fim` on the day they left, so
   a past date still filters with the roster of that day.
3. Review `POLICY_TERMS` in `articles/headlines.py` (Bolsa Família, SUS, INSS,
   Receita Federal, novo PAC...). The generic terms ("governo", "presidente",
   "ministro/ministra", "Planalto", "ministério") carry over unchanged.
4. Bump `CODEBOOK` in `articles/label.py` (for example `pulso-da-capa-2`): the
   wording of the questions changed, so new rows are written beside the old
   ones and past weeks stay reproducible.

`governo.genericos` and `governo.genericos.exceto` came from the g1 study, where
they matched URL slugs. The headline filter does not use them; they stay in the
file as reference.
