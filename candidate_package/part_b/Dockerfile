# Part B 測試環境：PySpark 4.1 + Delta Lake 4.3（對齊 Microsoft Fabric Runtime 2.0）
#
#   建置：docker build -t lion-partb .
#   執行：docker run --rm -v "${PWD}:/work" lion-partb            # 跑全部測試
#         docker run --rm -v "${PWD}:/work" lion-partb pytest tests/test_example.py -q
#
# Windows PowerShell 的 ${PWD} 可直接用；cmd.exe 請改用 %cd%。
FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYSPARK_PYTHON=python \
    SPARK_LOCAL_IP=127.0.0.1

RUN apt-get update \
 && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps \
 && rm -rf /var/lib/apt/lists/*

ENV JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64

COPY requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

# 預先下載 Delta 的 jar（之後離線也能起 SparkSession）
RUN python - <<'PY'
from pyspark.sql import SparkSession
from delta import configure_spark_with_delta_pip
b = (SparkSession.builder.master("local[1]").appName("warmup")
     .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
     .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
     .config("spark.ui.enabled", "false"))
spark = configure_spark_with_delta_pip(b).getOrCreate()
spark.range(3).write.format("delta").mode("overwrite").save("/tmp/warmup_delta")
print("delta ok:", spark.read.format("delta").load("/tmp/warmup_delta").count())
spark.stop()
PY

WORKDIR /work
CMD ["pytest", "-q", "-p", "no:cacheprovider"]
