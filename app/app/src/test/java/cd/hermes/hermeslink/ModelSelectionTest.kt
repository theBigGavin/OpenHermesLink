package cd.hermes.hermeslink

import org.junit.Assert.assertEquals
import org.junit.Test

/** 选中判据必须按 (provider, model) 比对，重名模型不能跨 provider 同时选中。 */
class ModelSelectionTest {

    @Test
    fun sameModelNameUnderDifferentProvidersOnlySelectsItsOwnProvider() {
        val catalogue = listOf(
            "p1" to listOf("m"),
            "p2" to listOf("m"),
        )
        val current = "p1" to "m"

        val chosen = catalogue.flatMap { (provider, models) ->
            models.map { model -> provider to isModelChosen(current, provider, model) }
        }

        assertEquals(
            listOf("p1" to true, "p2" to false),
            chosen,
        )
    }

    @Test
    fun nothingIsChosenWhenCurrentIsNull() {
        assertEquals(false, isModelChosen(null, "p1", "m"))
    }

    @Test
    fun modelNameAloneDoesNotSelectAcrossProviders() {
        val current = "p1" to "m"
        assertEquals(false, isModelChosen(current, "p2", "m"))
        assertEquals(true, isModelChosen(current, "p1", "m"))
    }
}
