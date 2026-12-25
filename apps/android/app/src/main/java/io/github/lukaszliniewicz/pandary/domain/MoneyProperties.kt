package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.t
import java.time.LocalDate
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

private val moneyAmountPattern = Regex("^(0|[1-9][0-9]{0,11})(\\.[0-9]{1,4})?$")
private val moneyCurrencyPattern = Regex("^[A-Z]{3}$")
private val moneyDatePattern = Regex("^(?!0000)[0-9]{4}-[0-9]{2}-[0-9]{2}$")
private val moneyKeys = setOf("amount", "currency", "basis", "as_of", "notes")

/** Offer specialised controls only for the structured, server-pinned price contract. */
val AttributeDefinition.isMoneyProperty: Boolean
    get() {
        if (stableKey !in setOf("purchase_price", "resale_value") ||
            valueType != "json"
        ) {
            return false
        }
        val properties = valueSchema["properties"] as? JsonObject ?: return false
        val required = (valueSchema["required"] as? JsonArray)
            ?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
        return (valueSchema["type"] as? JsonPrimitive)?.content == "object" &&
            ((properties["amount"] as? JsonObject)?.get("type") as? JsonPrimitive)
                ?.content == "string" &&
            ((properties["currency"] as? JsonObject)?.get("type") as? JsonPrimitive)
                ?.content == "string" &&
            required.containsAll(listOf("amount", "currency", "basis"))
    }

fun parseMoneyAttributeInput(definition: AttributeDefinition, raw: String): JsonObject =
    validateMoneyAttributeValue(
        Json.parseToJsonElement(raw),
        allowEstimate = definition.stableKey == "resale_value",
    )

/** Keep the amount as its original decimal string throughout offline storage and replay. */
fun validateMoneyAttributeValue(value: JsonElement, allowEstimate: Boolean = true): JsonObject {
    val money = value as? JsonObject ?: error(t("Enter an amount and its currency."))
    require(money.keys.all { it in moneyKeys }) { t("Check the recorded value.") }
    val amount = money.stringMember("amount")
    require(amount != null && moneyAmountPattern.matches(amount)) {
        t("Use an amount such as 249.99, with up to four decimal places.")
    }
    val currency = money.stringMember("currency")
    require(currency != null && moneyCurrencyPattern.matches(currency)) {
        t("Enter a three-letter currency code, such as PLN or EUR.")
    }
    val basis = money.stringMember("basis")
    require(
        basis in listOfNotNull("user_provided", "evidence", "estimate".takeIf { allowEstimate }),
    ) { t("Choose how this value was obtained.") }
    if ("as_of" in money) {
        val date = money.stringMember("as_of")
        require(date != null && moneyDatePattern.matches(date)) { t("Choose a valid value date.") }
        require(LocalDate.parse(date).toString() == date) { t("Choose a valid value date.") }
    }
    if ("notes" in money) {
        val notes = money.stringMember("notes")
        require(notes != null && notes.length <= 1_000) {
            t("Keep value notes within 1,000 characters.")
        }
    }
    return money
}

/** Returns null for other structured properties, preserving their existing presentation. */
fun moneyDisplayValue(value: JsonElement): String? {
    val money = (value as? JsonObject)?.takeIf { "currency" in it && "basis" in it } ?: return null
    if (runCatching { validateMoneyAttributeValue(money) }.isFailure) return null
    val basis = when (money.stringMember("basis")) {
        "user_provided" -> t("User-provided")
        "evidence" -> t("From evidence")
        else -> t("Estimate")
    }
    return buildString {
        append("${money.stringMember("amount")} ${money.stringMember("currency")} · $basis")
        money.stringMember("as_of")?.let { append(" · $it") }
    }
}

private fun JsonObject.stringMember(key: String): String? =
    (get(key) as? JsonPrimitive)?.takeIf(JsonPrimitive::isString)?.content
