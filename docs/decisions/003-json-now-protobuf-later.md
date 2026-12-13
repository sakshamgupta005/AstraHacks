# ADR-003: JSON with schema_version now, Protobuf later

**Status:** accepted (Day 1)

## Context
Messages need a stable contract. Readability matters during a 5-day build; bandwidth
matters at 270k batteries over cellular.

## Decision
- **Now:** JSON (orjson) validated by pydantic v2 models. Every message has an integer
  `schema_version`; the major version is also in the topic name (`telemetry.v1`).
- **Later:** move the wire format to Protobuf (or Avro) with a schema registry, keeping the
  same field names and units. Redpanda ships a schema registry.

## Why
- JSON is debuggable with `rpk topic consume` and readable in the demo.
- pydantic gives one source of truth for types, ranges and docs.
- A version field from day one means we can change format without guessing what a
  message is.

## Consequences
- JSON is roughly 3× larger than Protobuf and slower to parse; fine at 1.7k msgs/s, revisit
  if ingest CPU or device bandwidth becomes the bottleneck.
- Breaking changes go to a new topic version; consumers can read both during migration.
