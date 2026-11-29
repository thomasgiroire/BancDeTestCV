import assert from "node:assert/strict";
import { BeforeAll, Given, When, Then, setDefaultTimeout } from "@cucumber/cucumber";
import { BenchActionResult, BenchCliClient, SlotId } from "../benchCli.js";

// Chaque appel CLI ouvre le port série (reset DTR UNO R3 ~2.2s + mouvement servo + lecture PC/SC).
// On fixe un timeout confortable de 20s par step matériel.
setDefaultTimeout(20_000);

// En mode banc de test, `noReader: true` (défaut) évite tout accès PC/SC concurrent
// avec le logiciel métier testé : c'est l'automate qui vérifie l'état de la carte.
const bench = new BenchCliClient({ noReader: true });
const lastResultsBySlot = new Map<SlotId, BenchActionResult>();

function toSlotId(rawSlot: number): SlotId {
  if (rawSlot !== 1 && rawSlot !== 2) {
    throw new Error(`Numéro de fente invalide : ${rawSlot} (attendu : 1 ou 2)`);
  }
  return rawSlot;
}

BeforeAll(async function () {
  const status = await bench.status();
  assert.equal(
    status.arduino.connected,
    true,
    `Arduino du banc non connecté (${status.arduino.error ?? "aucun port détecté"})`
  );
  assert.equal(
    status.calibration_exists,
    true,
    `Fichier de calibration introuvable (${status.calibration_path}). Exécutez 'banc-cv calibrate --slot <1|2>'.`
  );
});

Given("que la carte est retirée de la fente {int} du lecteur", async function (slotNum: number) {
  const slot = toSlotId(slotNum);
  const res = await bench.removeCard(slot);
  lastResultsBySlot.set(slot, res);
});

Given("que la carte est insérée dans la fente {int} du lecteur", async function (slotNum: number) {
  const slot = toSlotId(slotNum);
  const res = await bench.insertCard(slot);
  lastResultsBySlot.set(slot, res);
});

When("j'insère physiquement la carte dans la fente {int} du lecteur", async function (slotNum: number) {
  const slot = toSlotId(slotNum);
  const res = await bench.insertCard(slot);
  lastResultsBySlot.set(slot, res);
});

When("je retire physiquement la carte de la fente {int} du lecteur", async function (slotNum: number) {
  const slot = toSlotId(slotNum);
  const res = await bench.removeCard(slot);
  lastResultsBySlot.set(slot, res);
});

Then(
  "la carte de la fente {int} est détectée lisible avec un ATR non vide",
  function (slotNum: number) {
    const slot = toSlotId(slotNum);
    const res = lastResultsBySlot.get(slot);
    assert.ok(res, `Aucune action enregistrée sur la fente ${slot}`);
    assert.equal(res.readable, true, `La carte de la fente ${slot} devrait être lisible`);
    assert.ok(res.atr && res.atr.length > 0, "L'ATR retourné par le lecteur ne doit pas être vide");
  }
);

Then("la carte n'est plus présente dans la fente {int} du lecteur", function (slotNum: number) {
  const slot = toSlotId(slotNum);
  const res = lastResultsBySlot.get(slot);
  assert.ok(res, `Aucune action enregistrée sur la fente ${slot}`);
  assert.equal(res.readable, false, `La carte de la fente ${slot} ne devrait plus être lisible`);
});
