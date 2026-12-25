package io.github.lukaszliniewicz.pandary.printing

/** One identity line on a label; the renderer owns its type size and letter spacing. */
internal enum class LabelTextRole {
    Code,
    HumanCode,
    Name,
    Kind,
    Breadcrumb,
}

internal data class LabelTextLine(val role: LabelTextRole, val text: String)

/**
 * ADR 0020 layout decision, kept free of Android graphics so it is unit-testable.
 *
 * A server-assigned record code replaces `human_code` as the bold first line. When the
 * template still prints `human_code`, it moves to the smallest last line on stock tall
 * enough for it. On 12-15 mm stock a third line is not usefully legible, so `human_code`
 * is dropped before the name is. Without a code the existing layout is unchanged.
 * The QR payload is never affected.
 */
internal fun labelTextLines(
    document: LabelDocument,
    fields: LabelFieldSpecification,
    compact: Boolean,
): List<LabelTextLine> {
    val code = document.code?.trim()?.takeIf(String::isNotEmpty)
    val codePrinted = fields.code && code != null
    val name = document.name?.trim()?.takeIf(String::isNotEmpty)
    val kind = document.kind?.trim()?.takeIf(String::isNotEmpty)
    return buildList {
        if (codePrinted) {
            add(LabelTextLine(LabelTextRole.Code, requireNotNull(code)))
        } else if (fields.humanCode) {
            add(LabelTextLine(LabelTextRole.HumanCode, document.humanCode))
        }
        if (fields.name && name != null) {
            add(LabelTextLine(LabelTextRole.Name, name))
        }
        // On 12-15 mm stock a further line is technically renderable but not usefully
        // legible at 203 dpi, so the machine code goes first and the name stays.
        if (!compact) {
            if (fields.kind && kind != null) {
                add(LabelTextLine(LabelTextRole.Kind, kind))
            }
            if (fields.breadcrumb && document.breadcrumb.isNotEmpty()) {
                add(
                    LabelTextLine(
                        LabelTextRole.Breadcrumb,
                        document.breadcrumb.joinToString(" / "),
                    ),
                )
            }
            if (codePrinted && fields.humanCode) {
                add(LabelTextLine(LabelTextRole.HumanCode, document.humanCode))
            }
        }
    }
}
