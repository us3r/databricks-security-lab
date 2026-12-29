# Databricks notebook source
# MAGIC %md
# MAGIC # LANL Windows events: download one day
# MAGIC Source: [Unified Host and Network Data Set](https://csr.lanl.gov/data/2017/) (public domain), Imperial College mirror.
# MAGIC
# MAGIC Downloads **one file** (494 MB) to a volume and checks its SHA-256. A second run skips the download.

# COMMAND ----------

dbutils.widgets.text("catalog", "")
dbutils.widgets.text("schema", "")

# COMMAND ----------

import hashlib
import os
import shutil
import tempfile
import urllib.request

FILE = "wls_day-03.bz2"
URL = f"https://lanl.ma.ic.ac.uk/data/2017/wls/{FILE}"
SHA256 = "6700881bf9f40153902dd3cfb8d245cd1e6a11290420d80a0a4eef88b428e759"

catalog, schema = dbutils.widgets.get("catalog"), dbutils.widgets.get("schema")
assert catalog and schema, "Fill in the catalog and schema widgets"
target_dir = f"/Volumes/{catalog}/{schema}/so_files/lanl"
target = f"{target_dir}/{FILE}"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()


if os.path.exists(target) and sha256(target) == SHA256:
    print("Already downloaded:", target)
else:
    os.makedirs(target_dir, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        local = f"{tmp}/{FILE}"
        with urllib.request.urlopen(URL, timeout=60) as r, open(local, "wb") as f:
            shutil.copyfileobj(r, f, 8 << 20)
        # Check before copying, so a broken file never reaches the volume.
        assert sha256(local) == SHA256, "Checksum mismatch: download again"
        shutil.copyfile(local, target)
    print("Downloaded:", target)

print(f"{os.path.getsize(target) / 1e6:.0f} MB")

# COMMAND ----------

# First lines, to confirm that Spark reads the compressed file directly.
display(spark.read.text(target).limit(5))
