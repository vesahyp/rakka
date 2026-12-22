"""events — CloudFront /t.gif beacon hits from vesahyp.github.io, one
typed table. keitos' transform with one host: the `site` column stays,
constant 'rakka', so the SQL nodes and the board keep the shared shape.

The beacon query string is DOUBLE URL-encoded. The tracker encodes each
value, then CloudFront encodes the whole field again when it writes the
log, so parse_qs peels one layer and unquote peels the other.

Positional columns of a CloudFront standard log (headerless TSV):
  _c0 date  _c1 time  _c2 x-edge-location  _c7 cs-uri-stem
  _c10 cs(User-Agent)  _c11 cs-uri-query

The client IP (_c4) is read only by clavesa's shared classifier
(clavesa_bots.flag_bots), to tell datacenter ranges from people, and is
never kept. The raw logs hold it for their 90 days.

Every beacon field rides along in the `q` map rather than being
flattened, so a new event needs no schema change here to be countable.

Bots are flagged, never dropped: human metrics filter on is_bot and the
crawler story stays visible.
"""

from urllib.parse import parse_qs, unquote

from clavesa_bots import flag_bots
from pyspark.sql import DataFrame, functions as F
from pyspark.sql.types import MapType, StringType


def _parse_qs(query):
    """cs-uri-query -> {beacon field: fully decoded value}."""
    out = {}
    if not query or query == "-":
        return out
    for key, vals in parse_qs(query, keep_blank_values=True).items():
        if vals:
            out[key] = unquote(vals[0])
    return out


# The game's events that only a player causes.
INTERACTION_EVENTS = ("run_start", "pick", "altar", "altar_refund", "altar_import")


def transform(spark, inputs: dict[str, DataFrame]) -> dict[str, DataFrame]:
    parse_udf = F.udf(_parse_qs, MapType(StringType(), StringType()))

    beacons = (
        inputs["logs"]
        .where(F.col("_c7") == "/t.gif")
        .where(F.col("_c11").isNotNull() & (F.col("_c11") != "") & (F.col("_c11") != "-"))
        .withColumn("site", F.lit("rakka"))
        .withColumn("q", parse_udf(F.col("_c11")))
        .withColumn("e", F.col("q")["e"])
        .withColumn("sid", F.col("q")["sid"])
        # The window ("1280x720", session_start only) and navigator.webdriver:
        # what the classifier needs beside the user agent and the IP.
        .withColumn("viewport", F.expr(
            "CASE WHEN q['e'] = 'session_start' THEN concat(nullif(q['vw'], ''), 'x', nullif(q['vh'], '')) END"))
        .withColumn("webdriver", F.expr("nullif(q['wd'], '')"))
    )
    classified = flag_bots(beacons, ua="_c10", ip="_c4", session="sid", event="e",
                           viewport="viewport", webdriver="webdriver",
                           interaction_events=INTERACTION_EVENTS)

    events = classified.select(
        F.col("site"),
        F.col("e"),
        F.col("q")["uid"].alias("uid"),
        F.col("sid"),
        F.col("q")["p"].alias("path"),
        # The beacon's own millisecond clock; the log's date column is the
        # fallback so a wrong device clock cannot misfile events forever.
        F.expr("timestamp_millis(TRY_CAST(q['t'] AS BIGINT))").alias("event_ts"),
        F.coalesce(
            F.expr("to_date(timestamp_millis(TRY_CAST(q['t'] AS BIGINT)))"),
            F.to_date(F.col("_c0")),
        ).alias("day"),
        F.hour(F.to_timestamp(F.concat_ws(" ", F.col("_c0"), F.col("_c1")))).alias("hour"),
        F.col("_c2").alias("edge"),
        F.col("is_bot"),
        F.col("bot_name"),
        F.col("q").alias("q"),
    ).where(F.col("e").isNotNull() & (F.col("e") != ""))

    return {"default": events}
