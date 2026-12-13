# ADR-001: Redpanda instead of Apache Kafka

**Status:** accepted (Day 1)

## Context
We need a durable, partitioned log between battery telemetry and storage, runnable on one
laptop for the demo and credible for 270k batteries.

## Decision
Use **Redpanda** (single container) and talk to it with the standard Kafka protocol
(`aiokafka`).

## Why
- One container, no ZooKeeper/KRaft tuning or JVM heap; starts in seconds and fits a
  laptop's RAM budget next to TimescaleDB.
- Kafka-API compatible: topics, partitions, consumer groups and offsets behave the same,
  so the code moves to Apache Kafka / MSK / Confluent unchanged if Battery Smart prefers.
- Ships a web console for the demo.

## Consequences
- Some Kafka ecosystem extras (Kafka Streams, certain Connect plugins) aren't the focus;
  we don't use them.
- Production sizing would need a 3-node cluster with replication factor 3; the dev
  compose runs one node with RF=1.
