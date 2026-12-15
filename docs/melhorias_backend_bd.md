# Backend, base de dados e frontend: o que falta e o que faríamos

Revisão do código de [backend/](../backend/) e [database/](../database/) a 28/10 e de [frontend/](../frontend/) a
29/10. Os 150 testes passam e não há nada partido: são melhorias, ordenadas por componente e por importância. Só o
ponto 1 deve ser feito **antes da defesa**; o resto entra como lacuna conhecida e próximo passo.

| # | Onde | Problema | Gravidade | Quando |
|---|---|---|---|---|
| 1 | Supabase / RLS | Qualquer conta criada no Supabase Auth lê todos os pacientes | **Crítico** | **Feito a 15/12** (falta desligar o signup no dashboard) |
| 2 | BD + backend | A idade do paciente fica congelada na BD | Médio | Depois |
| 3 | Backend | Os dados clínicos de um paciente existente nunca se atualizam | Médio | Depois |
| 4 | Backend | Os papéis (`admin`/`doctor`/`receptionist`) não têm efeito | Médio (lacuna assumida) | **Feito a 15/12** |
| 5 | Backend | `MLEngine(models_dir="")` na rota depende de o `app.py` já o ter criado | Baixo | Quando houver tempo |
| 6 | BD | `neighbourhood_stats` agrega as 110 mil consultas em cada pedido | Baixo (hoje) | Quando os dados crescerem |
| 7 | BD | `ON DELETE CASCADE` apaga as previsões com o paciente | A decidir | Com a auditoria |
| 8 | Backend | 5 idas à rede por marcação (~0,6 s) | Baixo | Só se a latência for problema |
| 9 | Frontend | Uma presença registada não se pode corrigir | Médio | Depois |
| 10 | Frontend | Um número de paciente mal escrito cria a consulta para outra pessoa, sem aviso | Médio | **Feito** (#22): botão Verificar paciente e `GET /api/v1/patients/<id>` |
| 11 | Frontend | O bairro é texto livre: uma gralha cria um bairro "novo" | Médio | Depois |
| 12 | Frontend | Uma conta sem perfil em `profiles` consegue entrar | Baixo | **Feito a 15/12** |
| 13 | Frontend | Erros de leitura e sessão expirada não são tratados | Baixo | **Feito a 15/12** |
| 14 | Frontend | Um erro na marcação apaga o formulário | Baixo | **Feito** (#22): só se limpa depois de uma consulta criada |
| 15 | Frontend | "Só consultas futuras" filtra, na verdade, consultas por registar | Baixo | **Feito** (#22): "Só consultas por registar" |

---

## 1. RLS: "tem login, vê tudo" (crítico)

> **Feito a 15/12**, com a função `staff_role()` em vez do `EXISTS` abaixo (ver README, [Papéis](../README.md#papéis)).
> Falta o passo 1, que é no dashboard do Supabase.

**Problema.** As políticas de leitura são `TO authenticated USING (true)`
([schema.sql:142-170](../database/schema.sql#L142-L170)): basta ter conta no Supabase Auth. Por omissão, o Supabase
deixa **qualquer pessoa criar conta** só com a publishable key, que não é considerada segredo. Quem o fizer lê todos os
pacientes, consultas e previsões, e pode marcar presenças.

**Correção (duas camadas):**

1. **Dashboard do Supabase** (5 min): Authentication → Sign In / Providers → desligar *Allow new users to sign up*.
   Os funcionários continuam a ser criados à mão (README, passo 4.3).
2. **SQL** (30 min, com testes): exigir que o utilizador tenha linha em `profiles`. Assim o `profiles` passa a
   controlar quem é funcionário, mesmo que o signup volte a ser ligado por engano.

   ```sql
   DROP POLICY IF EXISTS "Ler pacientes" ON patients;
   CREATE POLICY "Ler pacientes" ON patients
       FOR SELECT TO authenticated
       USING (EXISTS (SELECT 1 FROM profiles WHERE id = (SELECT auth.uid())));
   ```

   O mesmo `USING` nas políticas "Ler consultas", "Registar presença" (no `USING` e no `WITH CHECK`, junto à condição
   da data) e "Ler previsões". As vistas usam `security_invoker`, por isso herdam a regra. O `(SELECT auth.uid())` é
   calculado uma vez por query em vez de uma vez por linha.

   Testar em [tests/database/test_schema.py](../tests/database/test_schema.py): um utilizador autenticado **sem** perfil não vê nenhuma linha.

## 2. Idade congelada → data de nascimento

**Problema.** `patients.age` é guardada uma vez. O [load_data.py](../database/load_data.py#L40) fica com a idade da
consulta mais recente, e um paciente marcado hoje terá a mesma idade daqui a cinco anos. No dataset, `Age` é a idade
**no dia da consulta** (muda entre consultas do mesmo paciente), por isso o modelo espera isso.

**O que faríamos.** Guardar `birth_date` e calcular a idade na data da consulta. O modelo não muda: continua a receber
`Age`.

- Pacientes importados: o CSV não tem datas de nascimento. Estimar `birth_date = appointment_day − age anos` (erro
  inferior a 1 ano, a mesma precisão da `Age` do dataset) e guardar `birth_date_estimated = true`.
- Pacientes novos: o formulário pede a data e `birth_date_estimated = false`.

| Ficheiro | Mudança |
|---|---|
| [schema.sql](../database/schema.sql) | `birth_date DATE NOT NULL`, `birth_date_estimated BOOLEAN`; migrar a tabela que já está no Supabase |
| [load_data.py](../database/load_data.py) | Estimar a data a partir da idade e do dia da consulta |
| [schemas.py](../backend/src/domain/schemas.py) | `birth_date` em vez de `age`: não pode estar no futuro, idade até 120 |
| [features.py](../shared/noshow_shared/features.py) | `Age` = anos completos entre `birth_date` e `appointment_day` |
| Frontend | Campo de data no formulário |
| Testes | Idade calculada na véspera e no dia do aniversário |

**Trade-off (RGPD).** A data de nascimento, junta com o sexo e o bairro, identifica muito mais do que a idade.
Alternativa mais minimalista: guardar só o **ano** de nascimento (mesmo erro de ±1 ano, identifica muito menos). Num
sistema real estes dados viriam do sistema hospitalar, que já os tem.

## 3. Dados clínicos de pacientes existentes nunca se atualizam

**Problema.** Para um paciente que já existe, o frontend não envia `patient_data` e o backend usa o que está na BD
([v1_appointments.py:43](../backend/src/api/v1_appointments.py#L43)). Se o paciente passar a ter diabetes ou mudar de
bairro, o modelo nunca sabe. Não existe nenhuma forma de alterar um paciente.

**O que faríamos.** Uma rota própria, em vez de deixar a marcação sobrescrever o paciente (o `is_new_patient` existe
precisamente para um número mal escrito não estragar outro paciente):

```
PATCH /api/v1/patients/<patient_id>     @require_auth, corpo validado com PatientData
```

E, no frontend, um botão "Atualizar dados do paciente" no formulário de nova consulta. Faz sentido juntar com o ponto 2.

## 4. Papéis sem efeito

> **Feito a 15/12:** `receptionist` e `admin` marcam e registam presenças; o `doctor` só lê. O backend aplica-o com
> `@require_role` e o frontend esconde os formulários (ver README, [Papéis](../README.md#papéis)).

**Problema.** `profiles.role` existe, mas nem o backend nem o RLS o leem: um `doctor` pode fazer o mesmo que um
`receptionist`.

**O que faríamos.** Primeiro decidir quem pode fazer o quê (por exemplo, só `receptionist` e `admin` marcam, e só
`admin` vê a futura auditoria). Depois:

- no backend, um decorator `@require_role("receptionist", "admin")` que lê `profiles.role` do utilizador do token;
- no RLS, a mesma regra nas políticas de escrita.

Fica para quando se fizer a auditoria (FR-04), porque é aí que os papéis passam a importar.

## 5. `MLEngine(models_dir="")` na rota

**Problema.** [v1_appointments.py:54](../backend/src/api/v1_appointments.py#L54) só funciona porque o `app.py` já criou
a instância (singleton). Se alguém usar o blueprint sem passar pelo `create_app`, o motor tenta carregar os ficheiros
de `""` e falha com um erro pouco claro.

**Correção** (10 min), igual ao que já se faz com o Supabase:

```python
# app.py
app.extensions["ml"] = MLEngine(models_dir=models_dir)

# v1_appointments.py
ml = current_app.extensions["ml"]
```

## 6. `neighbourhood_stats` recalculada em cada pedido

**Problema.** Cada marcação faz `GROUP BY` sobre todas as consultas com resultado. Hoje são 110 mil e é rápido, mas o
custo cresce com os dados.

**O que faríamos (quando for preciso).** Uma tabela `neighbourhood_counts` atualizada por um trigger quando o `no_show`
de uma consulta muda, ou uma *materialized view* refrescada de hora a hora. A primeira mantém o risco em tempo real.
O teste de contrato que compara o risco da BD com o do treino continua a servir.

## 7. `ON DELETE CASCADE` de `patients` até `predictions`

**Problema.** Apagar um paciente apaga as consultas e as previsões. Com auditoria, pode interessar manter o histórico
(`ON DELETE RESTRICT`); com o RGPD (direito ao apagamento), apagar tudo pode ser exatamente o que se quer.

**O que faríamos.** Decidir quando se desenhar a auditoria. Uma opção é anonimizar o paciente em vez de o apagar.

> **15/12:** o `audit_log` não tem chaves estrangeiras, por isso o registo de quem viu e alterou o paciente fica
> mesmo que ele seja apagado. O `ON DELETE CASCADE` ficou como estava.

## 8. Latência: 5 idas à rede por marcação

Por cada `POST /predict-and-save`: validar o token, ler o paciente, ler o histórico, ler os bairros e chamar a RPC. Daí
os ~0,6 s, aceitáveis para uma clínica.

Se for preciso baixar a latência:

- validar o JWT localmente com as chaves públicas do Supabase (JWKS). Trade-off: uma sessão revogada continua válida
  até o token expirar;
- juntar as três leituras numa só função SQL. Trade-off: mais lógica em SQL.

## 9. Uma presença registada não se pode corrigir

**Problema.** Depois de guardada, a consulta sai da lista de pendentes
([registar_presenca.py](../frontend/src/pages/registar_presenca.py)) e não há nenhuma página para a alterar. Um erro
fica para sempre e entra nas features do modelo (histórico do paciente e risco do bairro). Além disso, ao guardar,
tudo o que não está marcado como falta fica como **presença**: quem guardar a meio do dia regista como presentes os
pacientes que ainda não chegaram.

**O que faríamos.**

- Trocar a caixa "Faltou" por três estados (*Por registar* / *Veio* / *Faltou*, com `SelectboxColumn`) e gravar só
  as linhas que mudaram de *Por registar*.
- Uma opção "Mostrar também as já registadas" para corrigir. O RLS já deixa alterar o `no_show` de consultas
  passadas, por isso é só interface.

## 10. Número de paciente mal escrito

**Problema.** Para um paciente existente, a marcação só pede o número
([nova_consulta.py](../frontend/src/pages/nova_consulta.py)). Um dígito trocado cria a consulta para outra pessoa, e a
previsão usa os dados dessa pessoa.

**O que faríamos.** Antes de confirmar, mostrar o resumo do paciente (sexo, idade, bairro), lido de `patients` (o RLS
já permite).

## 11. Bairro em texto livre

**Problema.** Uma gralha ("JARDIM CAMBURII") cria um bairro que o modelo não conhece, e o risco do bairro passa a ser
a média global. Os dados ficam partidos em dois nomes para o mesmo sítio.

**O que faríamos.** Uma `selectbox` com os bairros que já existem (da vista `neighbourhood_stats`), mais uma opção
"Outro" para os bairros novos.

## 12. Login sem perfil

> **Feito a 15/12:** o login faz `logout()` e mostra o erro; o backend responde 403 a uma conta sem perfil.

**Problema.** Se o utilizador não tiver linha em `profiles`, a app deixa entrar como `receptionist`
([app.py:46](../frontend/src/app.py#L46)), mas o backend recusa as marcações dessa pessoa (`created_by` referencia
`profiles`), com a mensagem pouco clara "O paciente ou o perfil do utilizador não existe".

**Correção** (15 min): no login, se não houver perfil, fazer `logout()` e mostrar "Esta conta não tem perfil de
funcionário". Junta-se bem com o ponto 1, que faz o mesmo do lado da BD.

## 13. Erros de leitura e sessão expirada

> **Feito a 15/12**, com a auditoria: as leituras passaram para o backend e usam o mesmo `BackendError` das escritas
> (rede em baixo, sessão expirada, 403, 500). As páginas mostram a mensagem em vez de um *stack trace*.

**Problema.** As leituras (páginas de previsões e de presenças) não têm `try/except`: se o Supabase estiver em baixo,
o Streamlit mostra um *stack trace*. E, se a sessão expirar sem conseguir renovar, o cliente Supabase volta ao papel
`anon`: o RLS devolve listas vazias e a página diz "Não há previsões" em vez de "A sessão expirou" (deduzido do
funcionamento do `supabase-py`, não testado).

**O que faríamos.** No `APIClient`, apanhar os erros de rede das leituras e lançar um erro com mensagem legível (como
já se faz com o `BackendError`); no início de cada página, se `get_session()` devolver `None`, voltar ao login.

## 14. Um erro na marcação apaga o formulário

**Problema.** O formulário usa `clear_on_submit=True`
([nova_consulta.py:16](../frontend/src/pages/nova_consulta.py#L16)): se o backend devolver 400 ou 409, os campos ficam
vazios e é preciso escrever tudo outra vez.

**O que faríamos.** `clear_on_submit=False` e limpar o formulário só depois de a consulta ser criada (por exemplo,
mudando a `key` do formulário).

## 15. "Só consultas futuras"

**Problema.** O filtro ([previsoes.py:16](../frontend/src/pages/previsoes.py#L16)) é `no_show IS NULL`: mostra também
consultas passadas que ninguém registou.

**Correção** (5 min): mudar o rótulo para "Só consultas por registar", que é o que o filtro faz e é útil assim.

---

## Fora de âmbito por agora

Ficam para a fase de infraestrutura (Docker e Kubernetes ainda não são para fazer):

- [backend/Dockerfile](../backend/Dockerfile), [mlops/Dockerfile](../mlops/Dockerfile) e
  [infra/docker-compose.yml](../infra/docker-compose.yml) estão vazios (os testes marcam-nos como `xfail`);
- trocar o servidor de desenvolvimento do Flask (`app.run`) por `gunicorn`;
- o `/health` só diz que o processo está vivo; para as *readiness probes* do K8s deve verificar também a BD e o modelo.

## Pormenores

- **Feito a 29/10:** a interface dizia "Probabilidade de faltar" e mostrava percentagens, o que contradiz a defesa
  ("pontuação de risco, não calibrada"). Passou a "Pontuação de risco", com duas casas decimais (ex.: `0.62`), em
  [previsoes.py](../frontend/src/pages/previsoes.py), [nova_consulta.py](../frontend/src/pages/nova_consulta.py) e
  [registar_presenca.py](../frontend/src/pages/registar_presenca.py). A coluna da BD continua a chamar-se
  `probability`.
- "Bolsa Família" ([nova_consulta.py:29](../frontend/src/pages/nova_consulta.py#L29)) é um programa social brasileiro
  que vem do dataset. Não se muda sem retreinar o modelo, mas é um bom exemplo do risco "treinado no Brasil" para a
  defesa.
- [schema.sql:45](../database/schema.sql#L45): o comentário dá `'XGBoost', 'LightGBM'` como exemplos, mas o
  `model_name` real inclui a data (`LightGBM_20261028`). Cada retreino gera um nome novo.
- As métricas de referência são as do treino em Docker de 14/12 (tabela do [README](../README.md#resultados)):
  threshold **0,58**, precisão **0,32**, recall **0,575** e ROC-AUC **0,733**, iguais às do
  [alinhamento_defesa.md](alinhamento_defesa.md). Os slides devem usar estas.
