# Guião da Defesa Intermédia (10 min + 5 min de perguntas)

Segue a estrutura do enunciado: problema e requisitos (2 min) → arquitetura (4 min) → decisões (2 min) → estado
(2 min). Os tempos à esquerda são acumulados. O texto é o que se diz, não para ler: cada um ensaia a sua parte por
palavras suas.

Divisão sugerida (escolham os nomes): **A** slides 1–2, **B** slides 3–4, **C** slides 5–6. Toda a gente tem de
conseguir explicar o fluxo do slide 6 e uma decisão do slide 5: vale 25% da nota.

---

## 0:00 · Capa · A

> Somos o grupo NN e o nosso projeto é o Preditor de Faltas a Consultas.

## 0:10 · Slide 1: Problema e requisitos · A

> Uma em cada cinco consultas é perdida porque o paciente falta sem avisar: são 20% nos dados que analisámos, 110 mil
> consultas. A equipa administrativa liga para confirmar, mas não sabe a quem ligar, por isso ou liga a todos ou liga
> ao acaso.
>
> Os utilizadores são a assistente administrativa, que marca consultas e decide a quem ligar, e o auditor, que tem de
> conseguir verificar quem acedeu aos dados dos pacientes.
>
> Os requisitos principais: prever o risco de cada consulta no momento da marcação (FR-01), com uma pontuação de risco e
> uma decisão "ligar / não ligar" (FR-02), mostrar a lista ordenada por risco (FR-03) e registar quem acede aos dados
> (FR-04).

## 1:00 · Slide 2: Drivers da arquitetura · A

> Destes requisitos, há quatro que mudam a arquitetura:
>
> - **FR-04, auditoria.** Se tem de ficar registado quem viu o quê, ninguém pode ir à base de dados por fora. Daí o
>   backend como porta única.
> - **NFR-01, treino separado da API.** Treinar demora minutos de CPU e não pode deixar as marcações lentas. Daí o
>   treino ser um componente à parte, que entrega o modelo como ficheiros.
> - **SEC-01, autenticação.** Só utilizadores autenticados. O token é validado no backend, e a base de dados aplica
>   regras de acesso (RLS): sem login não se lê nada, e com login só se pode alterar a presença.
> - **CON-01.** O sistema só sugere: não envia SMS, não remarca, não escreve no sistema do hospital. Por isso não há
>   nenhum componente com essas permissões.

## 2:00 · Slide 3: Arquitetura lógica · B

*Apontar para o diagrama: caixas contínuas = implementado; tracejado = planeado.*

> Temos cinco componentes. O **frontend** em Streamlit é o que o utilizador vê. O **backend** em Flask valida o token
> e os dados, calcula as features, chama o modelo e grava tudo. O **Supabase** guarda os dados e trata da
> autenticação. O **treino** produz o modelo a partir do dataset histórico. Os **ficheiros do modelo** são o contrato
> entre o treino e o backend.
>
> Uma marcação passa assim: o frontend faz login no Supabase e recebe um token. Envia a consulta ao backend com esse
> token. O backend lê o histórico do paciente e a taxa de faltas do bairro, prevê, e grava paciente, consulta e
> previsão numa só transação.
>
> A tracejado está o que falta. A auditoria. As leituras do frontend, que hoje vão diretas à base de dados e passam a
> ir pelo backend. E três processos agendados: um batch diário que atualiza as previsões, a monitorização do modelo e o
> retreino.
>
> Uma nota sobre o ciclo: registar uma falta não retreina o modelo, mas muda o histórico que o modelo recebe na
> previsão seguinte. Testámos com o modelo: o mesmo paciente, com cinco consultas passadas, tem 0,58 se não faltou a
> nenhuma e 0,67 se faltou a duas.

## 3:45 · Slide 4: Deployment · B

> Hoje o sistema corre como dois processos locais, o backend e o frontend, mais o Supabase na cloud.
>
> O alvo, que ainda é planeado, é Kubernetes:
> - o backend com duas réplicas, porque não guarda estado: se uma cair, a outra responde;
> - o treino como `Job`, porque corre uma vez e termina;
> - o batch, a monitorização e o retreino como `CronJob`;
> - os ficheiros do modelo num volume partilhado;
> - as chaves num `Secret`.
>
> A base de dados fica fora do cluster, no Supabase, porque já traz autenticação e regras de acesso, e é gerida por
> eles. Ter o Postgres dentro do cluster obrigava a construir tudo isso de raiz.

## 5:00 · Slide 5: Decisões · C

*Formato: requisito → decisão → razão → trade-off. Uma frase cada.*

> **D1: prever no momento da marcação, com um batch diário para atualizar (FR-01, FR-02).** Não há integração com o
> sistema do hospital: as consultas entram pela app, por isso é aí que os dados existem. Prever nesse momento demora
> menos de um segundo, e a assistente vê o risco enquanto ainda está com o paciente. O batch continua necessário
> porque o histórico muda: uma previsão feita há três semanas não sabe das faltas que houve entretanto.
> Trade-off: o modelo fica no caminho do pedido, e se falhar não se marcam consultas.
>
> **D2: o backend como porta única (FR-04, SEC-01).** As escritas já passam todas pelo backend: validação num só
> sítio e gravação atómica. No alvo, as leituras também, para a auditoria não poder ser contornada. Trade-off: um salto
> de rede extra, o backend passa a ser crítico, e a tabela de auditoria cresce sempre.
>
> **D3: treino separado do serviço, ligados por um contrato de ficheiros (NFR-01).** O treino não afeta a API. O
> pré-processamento vai dentro do modelo, e os testes garantem que o treino e a API calculam as mesmas features para a
> mesma consulta. Trade-off: trocar de modelo obriga a reiniciar o backend, e há dois sítios com código de features a
> manter sincronizados.

## 7:00 · Slide 6: Estado e lacunas · C

**Evidência** (capturas no slide):

> O que está feito: login com JWT, nova consulta com previsão na hora, lista por risco e registo de presenças. A
> segurança é feita com RLS: com o token de um utilizador, o frontend não consegue inserir pacientes nem alterar mais
> nada além da presença. Há 152 testes automáticos e a previsão demora 0,6 segundos.
>
> O modelo é um LightGBM, avaliado por tempo: treinado no passado e testado nos dias seguintes, sem fuga de
> informação. Tem ROC-AUC de 0,73 e precisão de 31%, contra 20% sem modelo. Parece baixo, mas o limiar foi escolhido
> pelo custo: cada chamada custa 3 minutos e cada falta evitada recupera 12 minutos em média, por isso ligar compensa a
> partir de 25%. Nos dias de teste, as horas de chamadas descem de 1322 para 469.

**Fluxo representativo** (diagrama):

> O paciente 123 marca consulta para segunda, dia 16. O frontend envia o pedido com o token. O backend valida o token
> e a data, lê o histórico (5 consultas, 2 faltas) e o bairro, calcula as 19 features, e o modelo dá 0,67. Como é
> acima de 0,57, fica risco alto. Grava tudo numa transação. No dia 16, regista-se se veio, e isso entra no histórico
> da próxima vez.

**Lacunas, próximo passo e risco:**

> A maior lacuna é a auditoria: ainda não existe, e os papéis ainda não restringem nada. O próximo passo é a tabela de
> auditoria e pôr as leituras a passar pelo backend. Depois, Docker e Kubernetes. Depois, monitorização e retreino.
>
> O risco principal é o modelo: foi treinado com dados do Brasil de 2016. Numa clínica portuguesa vai degradar-se, e é
> para o detetar que existe a monitorização, e para o corrigir que existe o retreino com dados locais.

## 9:30–10:00 · Folga

Se sobrar tempo: abrir a app e criar uma consulta de risco alto (ensaiar antes; senão, ficam as capturas).

Paciente novo para a demo: F, 30 anos, JARDIM DA PENHA, sem doenças. Com a consulta **para hoje** dá cerca de 0,11
(risco baixo); **para dia 16, sem SMS**, cerca de 0,72 (risco alto). O contraste mostra que o tempo de espera é o que
mais pesa. Os valores podem mudar ligeiramente, porque o risco do bairro vem das presenças registadas na BD. Usar um
número de paciente novo em cada tentativa: um número repetido dá 409.

---

## Perguntas: quem responde e que backup mostrar

| Pergunta provável | Quem | Backup |
|---|---|---|
| Onde estão os dados? | B | B1 |
| Como provam quem viu o quê? | C | Sem backup: é planeado (registo no backend, porque o Postgres não tem triggers em leituras) |
| Como fica no Kubernetes? | B | Slide 4 |
| Porque Flask / Supabase / Streamlit? | C | B2 |
| O modelo é bom o suficiente? | C | B3 |
| Como evitam a fuga de informação? | A | B4 |
| E se este componente falhar? | B | B5 |
| Como funciona o login? | A | B6 |

As respostas curtas estão no [alinhamento_defesa.md](alinhamento_defesa.md), secção 3.

**Regra de ouro:** se for planeado, dizer "planeado". "Isso ainda não está implementado; o plano é X, e o trade-off
é Y" vale mais do que fingir que existe.
