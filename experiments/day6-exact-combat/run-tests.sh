#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
if command -v javac >/dev/null; then compiler=(javac); else compiler=(java -m jdk.compiler/com.sun.tools.javac.Main); fi
"${compiler[@]}" -d "$build" baseline/*.java candidate/*.java
java -cp "$build" athena.campaign.MonteCarloCombatScorerTest
java -cp "$build" athena.campaign.ExactCombatScorerTest
for i in 1 2 3; do
  echo "JVM fork $i"
  if [[ $i == 1 ]]; then java -cp "$build" athena.campaign.CombatScorerComparison
  else java -cp "$build" athena.campaign.CombatScorerComparison timing-only; fi
done
for i in 1 2 3; do
  echo "Pipeline JVM fork $i"
  java -cp "$build" athena.campaign.PhasePipelineBenchmark
done
