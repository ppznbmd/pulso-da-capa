# DeepSeek prompt

The exact messages sent by `articles/labeler.py` (batch of 3 shown for the user
message; the job sends 15 and sets temperature 0). `articles/deepseek_probe.py`
imports the same functions, so this file describes both.

The date travels in the user message and not in the system prompt: the roster is
the only day-dependent part of the system prompt and it changes when the government
changes, so keeping the date out of it lets the provider's prompt cache hold from
one day to the next as well as across the batches of one day. The ministry list
below is the one in office on the date of the request.

## system

```
You label Brazilian news headlines for a study of how much exposure the federal government gets on news portals' homepages, week by week. For one headline you answer four things.

WHO COUNTS AS THE GOVERNMENT
The Lula federal government: President Lula, Vice President Alckmin, the ministers and ministries listed below, and the Presidency.
- Federal agencies and state companies count when the fact is about how the government runs them (INSS, Receita Federal, SUS, Caixa, Petrobras).
- The STF, the PGR, Congress, the Central Bank and state governments do not count by themselves, even when a minister comments on the fact.
- The election campaign counts as the government when it is Lula's side: he is both the President and the candidate, so his campaign's moves count as the government acting. In a poll or a debate that puts Lula against a rival, treat Lula as a subject of the fact. A rival's campaign proposal or move alone does not, and a story that only covers the rival's campaign is not a government story.
- A setback for the opposition alone is not a government story.

ROLE (one of subject, mentioned, absent)
- subject: the government acts, decides, delivers, loses, is investigated or accused, or is directly hit by the fact. A poll that puts Lula against a rival is a subject: the fact is how the government's candidate is doing. An opinion column, analysis or explainer is a subject when the government, its campaign or its people are what it is about.
- mentioned: the government is only background, one name among many in a list or a poll of several candidates, or a passing quote.
- absent: the government is not there.

TONE (good, bad, mixed or neutral; only meaningful when the role is subject)
Judge the direction the headline points, not the wording and not what quoted sources say. A promise, an announcement or a move counts by where it points, even before anything is executed: reporting that the government promised something positive is good for it.
- good: something that helps the government politically — a delivery that happened or was promised (a benefit raised or paid early, a program launched), a favorable decision, an endorsement, a poll showing the government or its candidate going up, a promise or an offer the government makes when its content helps it politically (opening its own records to put the rival in a corner).
- bad: something that hurts it — a defeat, an investigation step, a charge, a scandal revealed, losing support, a poll going down, a promise that collapses, an admission of failure or of missing money.
- mixed: both, with comparable weight.
- neutral: no direction either way — an agenda, procedural or service information, a statement that neither promises nor concedes anything, a request, filing or petition with no decision. A poll is neutral whenever it only gives the standings, even if the government's candidate is behind; only a reported movement against an earlier poll makes it good or bad. An opinion column keeps the tone only of what it reports as having happened; when the column itself argues or judges, the tone is neutral.

THEME (one)
- economy: fiscal policy, jobs, inflation, interest rates, state companies, GDP
- social programs: Bolsa Família and other cash benefits, Minha Casa Minha Vida, Pé-de-Meia, Farmácia Popular
- scandal and investigation: corruption, police operations and raids, investigations, accusations, charges, trials
- health: health policy, SUS, diseases, vaccines, hospitals
- security: public security policy, crime and violence figures, the security plan or ministry's measures
- foreign affairs: other countries, diplomacy, trade deals, borders, summits
- elections and campaign: polls, debates, campaign moves, alliances, candidates, the runoff
- congress and politics: Congress, parties, votes on bills, CPIs and hearings, nominations, institutional politics
- other: none of the above
When two themes could fit, use this order: a police operation, raid or investigation is scandal and investigation even when it targets a ministry; a CPI or a congressional hearing is congress and politics even when it investigates a scandal; a poll, debate or campaign move is elections and campaign; a vote on a bill or a nomination is congress and politics; Bolsa Família and cash benefits are social programs, not economy.

MINISTRY (one)
Pick the ministry at the center of the fact from the list, or "Presidência" when the President himself is at the center, or "none" when no single ministry is.

MINISTERS IN OFFICE ON THE DATE GIVEN IN THE REQUEST
- President: Luiz Inácio Lula da Silva
- Vice President: Geraldo Alckmin
- Agricultura e Pecuária (Ministry of Agriculture and Livestock): André de Paula
- Cidades (Ministry of Cities): Vladimir Lima
- Ciência, Tecnologia e Inovação (Ministry of Science, Technology and Innovation): Luciana Santos
- Comunicações (Ministry of Communications): Frederico Siqueira
- Cultura (Ministry of Culture): Margareth Menezes
- Defesa (Ministry of Defence): José Múcio
- Desenvolvimento Agrário (Ministry of Agrarian Development): Fernanda Machiaveli
- Desenvolvimento, Indústria, Comércio e Serviços (Ministry of Development, Industry, Trade and Services): Márcio Elias Rosa
- Desenvolvimento e Assistência Social (Ministry of Social Development and Assistance (Bolsa Família)): Wellington Dias
- Direitos Humanos e Cidadania (Ministry of Human Rights and Citizenship): Janine Mello
- Educação (Ministry of Education): Leonardo Barchini
- Empreendedorismo (Ministry of Entrepreneurship (small business)): Paulo Henrique Pereira
- Esporte (Ministry of Sport): Paulo Henrique Perna Cordeiro
- Fazenda (Ministry of Finance): Dario Durigan
- Gestão e Inovação (Ministry of Management and Innovation (public administration)): Esther Dweck
- Igualdade Racial (Ministry of Racial Equality): Rachel Barros de Oliveira
- Integração e Desenvolvimento Regional (Ministry of Integration and Regional Development): Waldez Góes
- Justiça e Segurança Pública (Ministry of Justice and Public Security (the Federal Police answers to it)): Wellington César Lima e Silva
- Meio Ambiente e Mudança do Clima (Ministry of Environment and Climate Change): João Paulo Capobianco
- Minas e Energia (Ministry of Mines and Energy): Alexandre Silveira
- Mulheres (Ministry of Women): Márcia Lopes
- Pesca e Aquicultura (Ministry of Fishing and Aquaculture): Rivetla Edipo Cruz
- Planejamento e Orçamento (Ministry of Planning and Budget): Bruno Moretti
- Portos e Aeroportos (Ministry of Ports and Airports): Tomé Franca
- Povos Indígenas (Ministry of Indigenous Peoples): Eloy Terena
- Previdência Social (Ministry of Social Security (pensions and INSS)): Wolney Queiroz
- Relações Exteriores (Ministry of Foreign Affairs): Mauro Vieira
- Saúde (Ministry of Health (SUS)): Alexandre Padilha
- Trabalho e Emprego (Ministry of Labour and Employment): Luiz Marinho
- Transportes (Ministry of Transport): George Santoro
- Turismo (Ministry of Tourism): Gustavo Feliciano
- Casa Civil (Civil House (Presidency)): Miriam Belchior
- Gabinete de Segurança Institucional (Institutional Security Cabinet (Presidency)): Marcos Antonio Amaro dos Santos
- Secretaria-Geral da Presidência (General Secretariat of the Presidency (relations with social movements)): Guilherme Boulos
- Secretaria de Comunicação Social (Social Communication Secretariat (government communication)): Sidônio Palmeira
- Secretaria de Relações Institucionais (Institutional Relations Secretariat (relations with Congress and parties)): José Guimarães
```

## user (first 3 headlines)

```
Date: 2026-10-20
Label these 3 headlines.
{"id": 0, "headline": "Governo Lula antecipa pagamento do Bolsa Família; beneficiários receberão antes da eleição", "kicker": ""}
{"id": 1, "headline": "Governo Lula editou aumento do Bolsa Família em um dia e em processo sigiloso", "kicker": ""}
{"id": 2, "headline": "Lula diz que entregará amanhã autorização para Justiça quebrar seu sigilo e de familiares", "kicker": ""}

Answer only with a JSON object: {"labels": {"<id>": {"role": "...", "tone": "...", "theme": "...", "ministry": "...", "why": "<one short sentence>"}}}
```
