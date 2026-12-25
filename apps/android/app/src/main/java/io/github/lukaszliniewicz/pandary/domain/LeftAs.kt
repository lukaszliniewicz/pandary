package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.t

/** What became of an archived thing, as the server spells it. */
enum class LeftAs(val wireValue: String) {
    WornOut("worn_out"),
    ThrownAway("thrown_away"),
    Sold("sold"),
    GivenAway("given_away"),
    Lost("lost"),
    TakenApart("taken_apart"),
    ;

    val label: String
        get() = when (this) {
            WornOut -> t("Worn out")
            ThrownAway -> t("Thrown away")
            Sold -> t("Sold")
            GivenAway -> t("Given away")
            Lost -> t("Lost")
            TakenApart -> t("Taken apart")
        }

    companion object {
        /** What a person can say of one thing. Taking it apart happens on the web. */
        val choices: List<LeftAs> = entries - TakenApart

        fun of(wireValue: String?): LeftAs? = entries.firstOrNull { it.wireValue == wireValue }
    }
}
