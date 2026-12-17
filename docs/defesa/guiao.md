# Guião da defesa final

Apresentação de 7 min ([slides](../Group_beatriz_thales_samuel_FinalDefence.pdf)) e demo de 8 min
([guião da demo](../demo/README.md)). O texto de cada slide é para dizer por palavras próprias, não para ler: serve
para acertar o conteúdo e o tempo (cerca de 130 palavras por minuto).

## Quem faz o quê

| Tempo | Slide | Quem |
|---|---|---|
| 0:00 | Capa | Beatriz (apresenta o grupo) |
| 0:00–1:00 | 1. Problema e objetivo | Beatriz |
| 1:00–2:30 | 2. Arquitetura final | Samuel |
| 2:30–4:00 | 3. Deployment no Kubernetes | Thales |
| 4:00–5:00 | 4. Decisões e trade-offs | Beatriz |
| 5:00–6:15 | 5. Validação | Thales |
| 6:15–7:00 | 6. Limitações e lições | Samuel |
| 7:00–15:00 | Demo | Thales conduz; cada um narra a sua parte |

Os números vêm todos do workbook e do Canvas: modelo `LightGBM_20261215`, threshold 0,58, ROC-AUC 0,733, precisão
0,320, recall 0,575 e F1 0,411.

## Apresentação

### 1. Problema e objetivo (Beatriz, 1 min)

> Uma em cada cinco consultas acaba em falta: no dataset que usámos, 110 mil consultas do Brasil em 2016, a taxa é
> de 20%. Para evitar isso, as clínicas ligam aos pacientes a confirmar, mas ligar a todos custa muito tempo.
>
> O nosso sistema dá a cada consulta uma pontuação de risco de falta, no momento da marcação, e volta a pontuá-la
> todos os dias com o histórico atualizado do paciente. A receção liga só a quem tem risco alto. Na simulação com os
> 8 dias de teste, as chamadas passam de 1322 para 469 horas, e evitam-se cerca de 1170 faltas.
>
> O sistema tem três papéis: a receção marca e regista presenças, o médico consulta as previsões e o administrador
> audita quem acedeu a que paciente. Também mede o modelo todos os dias. O Samuel explica como está montado.

### 2. Arquitetura final (Samuel, 1 min 30 s)

> Da esquerda para a direita: os utilizadores entram pelo frontend, em Streamlit, que só fala com o backend, em
> Flask. O backend é a única porta para os dados dos pacientes. Valida o token do Supabase e o papel, calcula as 19
> features, pede a pontuação ao modelo e grava a consulta, a previsão e a auditoria numa só transação.
>
> Porquê uma só porta? Porque o Postgres não regista leituras. Se o frontend lesse diretamente da base de dados,
> não havia forma de auditar quem viu o quê. É a decisão DEC-03.
>
> Depois de gravar, o backend publica o evento no Kafka. Se o Kafka estiver em baixo, a marcação grava na mesma.
> Um gerador simula sete outros hospitais com o dataset real, para haver volume e resultados conhecidos.
>
> Do lado direito, dois jobs Spark diários: um volta a pontuar as consultas futuras, o outro junta cada marcação ao
> seu resultado e mede o recall, o ROC-AUC e o drift. O treino corre à parte e publica o modelo no MLflow; o backend
> só o carrega. O Thales mostra como isto corre.

### 3. Deployment no Kubernetes (Thales, 1 min 30 s)

> Na defesa intermédia, o Kubernetes, a auditoria, as previsões diárias e a monitorização estavam planeados. Agora
> estão implementados, no minikube, num só nó.
>
> O backend tem duas réplicas, com readiness e liveness probes e limites de CPU e memória. O Ingress é a única
> entrada de fora, e leva tudo para o frontend: o backend não tem porta exposta. O Kafka corre como StatefulSet, com
> um broker em modo KRaft e volume próprio. O MLflow tem o seu volume, e os dois jobs Spark são CronJobs, às duas e
> às três da manhã.
>
> O treino é um Job lançado à mão. Fica fora do kustomization de propósito, para um apply não mudar o modelo em
> produção. Treina os cinco modelos, regista-os no MLflow e escolhe o melhor na validação. Esse só passa a production
> se for melhor do que o atual nos dias de teste; se não for, fica como candidate e nada muda.
>
> Em cada push, o CI corre o lint, os testes, valida os manifestos e constrói as seis imagens. A Beatriz explica as
> decisões que nos trouxeram aqui.

### 4. Decisões e trade-offs (Beatriz, 1 min)

> Cinco decisões, cada uma com o seu custo. O modelo: os quatro melhores ficam a menos de 0,005 de ROC-AUC uns dos
> outros. Escolhemos o LightGBM pela precisão, 0,320, porque uma chamada só compensa se pelo menos 25% dos
> sinalizados faltarem. O custo é o recall: 0,575, contra 0,678 do XGBoost. O threshold, 0,58, vem do custo de cada
> chamada e de cada falta.
>
> O MLflow deixa trocar de versão mudando só o alias; se falhar, o backend usa a cópia do volume. O Kafka permite
> vários produtores e reler o histórico, mas é mais um serviço, aqui sem replicação. O Spark corre em lote: uma vez
> por dia chega, com até um dia de atraso nos resultados. E as leituras só pelo backend, que o Samuel já explicou,
> custam mais latência e mais código. O Thales mostra como validámos.

### 5. Validação (Thales, 1 min 15 s)

> Os 14 requisitos estão cumpridos, e as NFRs foram medidas no cluster a 15 de dezembro, com os critérios fixados
> antes de medir.
>
> Em 200 marcações seguidas, o p95 foi de 1,48 segundos, para uma meta de 2. Com o treino completo a correr ao lado,
> 1,62 segundos e zero erros: o treino não afeta a API. Apagámos um pod do backend a meio de 200 marcações: zero
> erros, e o Deployment voltou a duas réplicas em 6,2 segundos.
>
> E em 1000 consultas reais, o treino e a API calculam exatamente as mesmas features.
>
> Em baixo, o modelo final: o ROC-AUC de 0,733 diz quão bem ordena as faltas acima das presenças; a precisão de
> 0,320 diz que um em cada três sinalizados falta, acima dos 25% a partir dos quais a chamada compensa; o recall de
> 0,575 diz que apanhamos mais de metade das faltas; e o F1 resume os dois.
>
> Cada requisito tem um cenário na folha Validação, e o CI corre 399 testes, mais 14 do Spark dentro da imagem. O
> Samuel fecha com o que falta.

### 6. Limitações e lições (Samuel, 45 s)

> Assumimos quatro limitações. O modelo foi treinado no Brasil em 2016, e a pontuação ordena o risco mas não é uma
> probabilidade calibrada. O retreino com os dados da base de dados ainda não existe, embora o job e a promoção
> controlada já estejam prontos. O Supabase e o nó do minikube são pontos únicos de falha. E o Kafka com um broker e o MLflow em
> SQLite não escalam assim.
>
> Aprendemos a testar no cluster cedo: o MLflow só ficou sem memória quando correu no Kubernetes. A avaliar por tempo: sem
> fuga de informação, o ROC-AUC desceu de 0,749 para 0,733. E que uma só porta para os dados é o que torna a
> auditoria possível. Agora, a demo.

## Demo (8 min)

O Thales conduz: teclado, terminal e browser. Quem narra fala enquanto ele mostra. Os comandos e a preparação estão
no [guião da demo](../demo/README.md).

| Tempo | Bloco | Narra | O que dizer |
|---|---|---|---|
| 0:00 | 1. Cluster | Thales | Os pods a correr: 2 réplicas do backend, Kafka, gerador, MLflow. O job das métricas arranca já. |
| 0:30 | 2. App | Beatriz | Rececionista: verificar o paciente, marcar e ver a pontuação; Previsões; registar a falta. Médico: vê, não marca. |
| 2:45 | 2. App (Auditoria) | Samuel | Admin: cada ação dos passos anteriores, com quem, o quê e quando. |
| 3:30 | 3. Kafka | Samuel | O evento da consulta marcada (`source: app`) no meio dos do gerador; a chave é o hospital. |
| 4:30 | 4. Resiliência | Thales | Apagar um pod do backend e marcar logo: o outro responde; o novo fica pronto em ~6 s. |
| 5:30 | 5. MLflow | Beatriz | A versão com o alias `production` é a que pontuou a consulta; as métricas do treino. |
| 6:30 | 6. Spark | Samuel | As métricas do modelo na janela de 7 dias; depois a nova pontuação diária. |
| 7:30 | Margem | — | — |

## Perguntas prováveis

Responde quem está indicado; qualquer um completa.

| Pergunta | Quem | Resposta curta |
|---|---|---|
| Porque o LightGBM, se o XGBoost tem melhor recall? | Beatriz | Os ROC-AUC estão a menos de 0,005. A precisão decide se a chamada compensa (≥ 25%); o LightGBM tem 0,320. |
| 0,58 quer dizer 58% de probabilidade? | Beatriz | Não. O treino dá mais peso às faltas, por isso a pontuação não está calibrada: é uma pontuação de risco. |
| O treino usa os dados novos da BD? | Beatriz | Não: usa o dataset, para ser reprodutível. Os dados novos entram nas pontuações diárias e na monitorização. O retreino com eles é o próximo passo. |
| Porque é que o backend é a única porta? | Samuel | O Postgres não regista leituras. Só o backend consegue auditar quem viu que paciente (FR-04). |
| E se o Kafka cair? | Samuel | A marcação grava na mesma: o Kafka é uma cópia dos eventos, não a fonte de verdade. O gerador espera que volte. |
| Porque Spark em lote e não streaming? | Samuel | As pontuações e as métricas só precisam de ser diárias. Streaming era mais complexidade sem ganho. |
| Porquê 1 broker? | Samuel | Chega para o volume. Em produção seriam 3: em KRaft, com 2, a falha de um para o cluster. |
| Como escolhem o modelo que vai para produção? | Samuel | O treino compara os 5 na validação walk-forward e escolhe o de maior ROC-AUC. Só substitui o de produção se, nos dias de teste, o ROC-AUC subir ≥ 0,005 e o recall não cair mais de 0,05. |
| Depois de uma promoção, a API usa logo o modelo novo? | Thales | Não: o backend carrega-o ao arrancar. Um `rollout restart` troca os 2 pods um a um, sem parar. O Spark lê o volume em cada corrida, por isso usa-o logo. |
| O que é o PSI? | Samuel | Compara a proporção de cada categoria de uma variável entre o treino e os últimos 7 dias. Abaixo de 0,1 é estável; a partir de 0,2 é drift. |
| O gerador mostra drift real? | Samuel | Não: reenvia o dataset do treino, por isso o PSI dele fica perto de 0. Serve para dar volume e testar o caminho Kafka → Spark → métricas. |
| O que é o KRaft? | Thales | O Kafka guarda os próprios metadados (tópicos, partições, líderes), sem o Zookeeper. O nosso broker é também o controller. |
| E se o MLflow estiver em baixo? | Thales | O backend desiste em ~10 s e usa o modelo do volume, que o treino escreve igual. Só não se treina. |
| E se o Supabase falhar? | Thales | Não há marcações: é o ponto único de falha assumido (L-04). O `/health` deteta-o e o pod sai do Service. |
| Porque não 2 réplicas do frontend? | Thales | O Streamlit guarda a sessão no pod; precisava de sticky sessions. A disponibilidade das previsões está no backend. |
| Como mediram as NFRs? | Thales | Um pod no cluster, 200 pedidos seguidos depois de 10 de aquecimento, p95 *nearest-rank*. Critérios fixados antes. |
| RGPD? | Samuel | Não guardamos nomes nem contactos, só um número. Supabase na UE (Irlanda). O sistema sugere; quem decide é uma pessoa. |
| Isto funciona em Portugal? | Beatriz | Ainda não se sabe: os padrões são do Brasil em 2016. O drift é medido todos os dias e o retreino com dados locais é o caminho. |

## Antes de cada ensaio

- Cronometrar a apresentação (6 a 7 min) e a demo (até 8 min), e comentar os tempos na issue dos ensaios.
- Correr o `scripts/demo_seed.sql` e seguir a preparação do guião da demo.
- Confirmar que o backend usa a versão com o alias `production` (`/health`); se não, `rollout restart` ao backend.
- Cada um explica a parte de outro, para qualquer membro conseguir responder a qualquer pergunta.
