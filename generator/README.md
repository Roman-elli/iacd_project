# Gerador de consultas

Reproduz o dataset real (`mlops/assets/appointments_dataset.csv`) no Kafka, como se fossem consultas de outros
hospitais. A app é o hospital 0; o gerador usa os hospitais 1..N. Serve para o Kafka ter volume e para o Spark ter
consultas com resultado conhecido para medir o modelo.

## O que publica

| Tópico | Quando | Conteúdo |
|---|---|---|
| `appointments` | `--rate` por segundo | `AppointmentScheduled` com `source="generator"`, `scheduled_at` = o instante mais recente (nos últimos 7 dias) com o dia da semana e a hora da marcação original, e `appointment_day` = esse dia + a antecedência original da linha; sem previsão (`probability` vazio) |
| `appointment-outcomes` | antecedência × `--seconds-per-day` depois da marcação | `AppointmentOutcome` com a falta real da linha |

- A hora e os dias da semana da marcação e da consulta seguem os do dataset. Com tudo marcado "agora", o PSI dessas
  3 variáveis acusava drift em todas as corridas do job de métricas (#39).
- Os eventos são os de [shared/noshow_shared/events.py](../shared/noshow_shared/events.py), os mesmos do backend. A chave
  das mensagens é o número do hospital.
- As linhas saem por ordem aleatória e cada volta ao dataset usa cada linha uma vez. Acabado o CSV, recomeça.
- Ficam de fora 11 linhas: ids de paciente não inteiros, idade negativa ou consulta antes da marcação.
- Ids das consultas: hospital × 10^16 + instante de arranque (ms) × 1000 + contador. São sempre maiores do que
  10^16, por isso não chocam com os ids da BD, e um reinício não repete ids.
- Se o Kafka estiver lento ou em baixo, espera em vez de deitar eventos fora (ao contrário do backend, que não pode
  atrasar o pedido). Ao parar (SIGTERM), envia o que tem na fila; os resultados que ainda não chegaram à hora perdem-se.

## Opções

Cada opção pode vir da linha de comandos ou de uma variável de ambiente (é assim no Kubernetes).

| Opção | Variável | Por omissão | O que faz |
|---|---|---|---|
| `--bootstrap-servers` | `KAFKA_BOOTSTRAP_SERVERS` | (obrigatória) | Kafka |
| `--hospitals` | `GENERATOR_HOSPITALS` | 7 | Hospitais simulados (1..N, até 99). Com menos de 7, a partição 0 dos tópicos fica vazia |
| `--rate` | `GENERATOR_RATE` | 2 | Marcações por segundo; 0 = sem pausa |
| `--seconds-per-day` | `GENERATOR_SECONDS_PER_DAY` | 10 | Segundos reais por dia de antecedência até sair o resultado. Com 10, metade dos resultados sai em menos de 1 min e o mais longo (179 dias) em 30 min |
| `--limit` | `GENERATOR_LIMIT` | sem limite | Parar depois de N marcações (espera pelos resultados antes de sair) |
| `--seed` | `GENERATOR_SEED` | aleatória | Semente da ordem das linhas e dos hospitais |
| `--dataset` | `DATASET_PATH` | `mlops/assets/...` (na imagem, `/app/data/...`) | CSV a reproduzir |

## Correr

No minikube, corre como Deployment ([infra/k8s/generator.yaml](../infra/k8s/generator.yaml)); ver os comandos em
[infra/k8s/README.md](../infra/k8s/README.md). Fora do cluster, com um Kafka acessível:

```bash
uv pip install -r generator/requirements.txt
python generator/src/generator.py --bootstrap-servers localhost:9092 --rate 5
python generator/src/generator.py --bootstrap-servers localhost:9092 --rate 0 --limit 5000 --seconds-per-day 0   # carga rápida
```

A imagem é construída a partir da raiz (precisa do `shared/` e do CSV): `docker build -f generator/Dockerfile -t noshow-generator:0.2 .`

Testes: [tests/generator/test_generator.py](../tests/generator/test_generator.py).
