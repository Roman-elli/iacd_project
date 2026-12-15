# Imagem dos jobs Spark (driver e executores). A imagem oficial do Spark traz Python 3.10, mas o model.pkl precisa
# das versões do treino (Python 3.12): por isso parte-se do python:3.12 e copia-se de lá o Spark, o Java e o
# entrypoint.sh, que é o que o Kubernetes chama nos pods do driver e dos executores.
FROM spark:4.3.0-scala2.13-java21-ubuntu AS spark

FROM python:3.12-slim-bookworm
# tini: usado pelo entrypoint.sh; libgomp1: o LightGBM precisa do OpenMP
RUN apt-get update && apt-get install -y --no-install-recommends tini libgomp1 procps curl \
    && rm -rf /var/lib/apt/lists/*

ENV JAVA_HOME=/opt/java/openjdk SPARK_HOME=/opt/spark
ENV PATH=$JAVA_HOME/bin:$SPARK_HOME/bin:$PATH
COPY --from=spark /opt/java/openjdk /opt/java/openjdk
COPY --from=spark /opt/spark /opt/spark
COPY --from=spark /opt/entrypoint.sh /opt/decom.sh /opt/

# Conector Kafka do Spark 4.3.0 e as suas dependências (versões do pom do spark-sql-kafka); driver JDBC do Postgres
# para o job diário ler o Supabase
RUN cd /opt/spark/jars \
    && M=https://repo1.maven.org/maven2 \
    && curl -fsSLO $M/org/apache/spark/spark-sql-kafka-0-10_2.13/4.3.0/spark-sql-kafka-0-10_2.13-4.3.0.jar \
    && curl -fsSLO $M/org/apache/spark/spark-token-provider-kafka-0-10_2.13/4.3.0/spark-token-provider-kafka-0-10_2.13-4.3.0.jar \
    && curl -fsSLO $M/org/apache/kafka/kafka-clients/3.9.2/kafka-clients-3.9.2.jar \
    && curl -fsSLO $M/org/apache/commons/commons-pool2/2.13.1/commons-pool2-2.13.1.jar \
    && curl -fsSLO $M/org/postgresql/postgresql/42.7.7/postgresql-42.7.7.jar

# Construída a partir da raiz do repositório, para incluir o shared/ e o dataset (referência do drift)
WORKDIR /opt/app
COPY spark/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY shared/ /shared/
RUN pip install --no-cache-dir /shared
COPY mlops/assets/appointments_dataset.csv data/
COPY spark/jobs/ .

# O PySpark vem do próprio Spark (sem pip install pyspark, que duplicaria os jars)
ENV PYTHONPATH=/opt/spark/python/lib/pyspark.zip:/opt/spark/python/lib/py4j-0.10.9.9-src.zip:/opt/app
ENV PYSPARK_PYTHON=python3 PYTHONUNBUFFERED=1

# Utilizador spark (uid 185), como na imagem oficial
RUN groupadd -g 185 spark && useradd -u 185 -g 185 -d /opt/spark -s /bin/bash spark
WORKDIR /opt/spark/work-dir
USER 185
ENTRYPOINT ["/opt/entrypoint.sh"]
