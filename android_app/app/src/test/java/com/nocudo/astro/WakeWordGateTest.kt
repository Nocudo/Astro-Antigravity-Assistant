package com.nocudo.astro.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.sin
import kotlin.random.Random

class WakeWordGateTest {

    private fun sineTone(freqHz: Double, amp: Double, count: Int = 1600): ShortArray =
        ShortArray(count) { i ->
            (amp * 32767.0 * sin(2.0 * PI * freqHz * i / 16000.0)).toInt().toShort()
        }

    @Test
    fun `noise floor tracks 15th percentile cleanly without spiking on speech bursts`() {
        val gate = WakeWordGate()
        repeat(8) { gate.pushFrame(sineTone(440.0, 0.015)) }
        val quietFloor = gate.noiseFloor
        assertTrue("Expected floor <= 0.020, got $quietFloor", quietFloor <= 0.020f)

        repeat(3) { gate.pushFrame(sineTone(440.0, 0.25)) }
        assertTrue("Expected floor to remain stable, got ${gate.noiseFloor}", gate.noiseFloor < 0.025f)
        assertTrue("Expected 1.6s peak ring to hold loud burst", gate.peakRecentRms > 0.15f)
    }

    @Test
    fun `spectral speech band ratio accepts 440Hz voice and rejects 80Hz hum`() {
        val gate = WakeWordGate()
        val voiceTone = sineTone(440.0, 0.12, 3200)
        val humTone = sineTone(80.0, 0.20, 3200)
        val rng = Random(42)
        val whiteNoise = ShortArray(3200) { (rng.nextDouble(-0.15, 0.15) * 32767.0).toInt().toShort() }

        assertTrue(gate.speechBandRatio(voiceTone) > 0.85f)
        assertTrue(gate.speechBandRatio(humTone) < 0.15f)
        assertTrue(gate.speechBandRatio(whiteNoise) < 0.60f)
    }

    @Test
    fun `soft normalization attenuates overdriven mic signals cleanly`() {
        val gate = WakeWordGate()
        val hotSignal = sineTone(500.0, 0.65, 3200)
        val normalized = gate.normalizeForOpenVocab(hotSignal)
        val normPeak = gate.peakFrameRms(normalized)
        assertTrue("Expected normalized peak ~0.12, got $normPeak", normPeak in 0.10f..0.15f)
    }

    @Test
    fun `stage2 accepts direct astro, homophone atroz after strong stage1, and rejects decoys`() {
        val gate = WakeWordGate()
        val samples = sineTone(440.0, 0.10, 4800)

        val validOpen = RecognitionSummary(
            text = "astro",
            words = listOf(RecognizedWord("astro", 0.10, 0.55, 0.92f)),
        )
        assertTrue(gate.evaluateStage2(validOpen, samples, requirePrefix = false, s1Conf = 0.90f, floor = 0.01f) is WakeDecision.Confirmed)

        // Requires prefix when strict mode is active
        assertTrue(gate.evaluateStage2(validOpen, samples, requirePrefix = true, s1Conf = 0.90f, floor = 0.01f) is WakeDecision.Rejected)

        val prefixedOpen = RecognitionSummary(
            text = "oye astro",
            words = listOf(
                RecognizedWord("oye", 0.05, 0.25, 0.95f),
                RecognizedWord("astro", 0.30, 0.70, 0.85f),
            ),
        )
        assertTrue(gate.evaluateStage2(prefixedOpen, samples, requirePrefix = true, s1Conf = 0.90f, floor = 0.01f) is WakeDecision.Confirmed)

        val atrozOpen = RecognitionSummary(
            text = "atroz",
            words = listOf(RecognizedWord("atroz", 0.10, 0.55, 0.85f)),
        )
        assertTrue(gate.evaluateStage2(atrozOpen, samples, requirePrefix = false, s1Conf = 0.91f, floor = 0.01f) is WakeDecision.Confirmed)

        val decoyOpen = RecognitionSummary(
            text = "patrón",
            words = listOf(RecognizedWord("patrón", 0.10, 0.55, 0.95f)),
        )
        val res = gate.evaluateStage2(decoyOpen, samples, requirePrefix = false, s1Conf = 0.95f, floor = 0.01f)
        assertTrue(res is WakeDecision.Rejected)
        assertEquals("no_wake_in_open:patrón", (res as WakeDecision.Rejected).reason)
    }
}
