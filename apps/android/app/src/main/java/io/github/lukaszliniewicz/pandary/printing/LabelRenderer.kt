package io.github.lukaszliniewicz.pandary.printing

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Typeface
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel
import io.github.lukaszliniewicz.pandary.text.t
import kotlin.math.floor
import kotlin.math.min
import kotlin.math.roundToInt

data class RenderedLabel(
    /** Raster in the orientation required by the printer transport. */
    val bitmap: Bitmap,
    /** Physical label orientation for an intelligible on-screen preview. */
    val previewBitmap: Bitmap,
    val monochromeBytes: ByteArray,
    val bytesPerRow: Int,
)

object LabelRenderer {
    fun render(
        document: LabelDocument,
        template: LabelTemplateSpecification,
        media: PrinterMediaPreset,
        model: PrinterModel,
    ): RenderedLabel {
        require(media.heightMm != null) {
            t("The first renderer requires fixed-height label stock.")
        }
        require(template.code.format == "qr") { t("Only QR identity labels are implemented.") }
        val physicalWidth = mmToDots(media.widthMm, model.geometry.dpi)
        val physicalHeight = mmToDots(media.heightMm, model.geometry.dpi)
        val physical = drawPhysicalLabel(
            width = physicalWidth,
            height = physicalHeight,
            dpi = model.geometry.dpi,
            document = document,
            template = template,
        )
        val printBitmap = if (media.rotation == "rotate_90") {
            Bitmap.createBitmap(
                physical,
                0,
                0,
                physical.width,
                physical.height,
                Matrix().apply { postRotate(90f) },
                false,
            )
        } else {
            physical
        }
        require(printBitmap.width <= model.geometry.printableWidthDots) {
            t(
                "{media} needs {width} cross-feed dots, but {model} exposes {dots}.",
                "media" to media.name,
                "width" to printBitmap.width,
                "model" to model.displayName,
                "dots" to model.geometry.printableWidthDots,
            )
        }
        model.geometry.maxFeedDots?.let { maximum ->
            require(printBitmap.height <= maximum) {
                t(
                    "{media} exceeds the model's maximum feed length.",
                    "media" to media.name,
                )
            }
        }
        val bytesPerRow = (printBitmap.width + 7) / 8
        return RenderedLabel(
            bitmap = printBitmap,
            previewBitmap = physical,
            monochromeBytes = packMonochrome(printBitmap, bytesPerRow),
            bytesPerRow = bytesPerRow,
        )
    }

    private fun drawPhysicalLabel(
        width: Int,
        height: Int,
        dpi: Int,
        document: LabelDocument,
        template: LabelTemplateSpecification,
    ): Bitmap {
        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)
        canvas.drawColor(Color.WHITE)
        val margin = mmToDots(template.marginsMm, dpi).coerceAtLeast(1)
        val availableHeight = (height - margin * 2).coerceAtLeast(1)
        val desiredQr = min(availableHeight, floor(width * 0.48).toInt())
        val matrix = QRCodeWriter().encode(
            if (template.code.payload == "human_code") document.humanCode else document.payload,
            BarcodeFormat.QR_CODE,
            1,
            1,
            mapOf(
                EncodeHintType.ERROR_CORRECTION to errorCorrection(template.code.errorCorrection),
                EncodeHintType.MARGIN to template.code.quietZoneModules,
                EncodeHintType.CHARACTER_SET to "ISO-8859-1",
            ),
        )
        val moduleDots = (desiredQr / matrix.width)
            .coerceAtMost(template.code.preferredModuleDots.coerceAtLeast(1))
        require(moduleDots >= template.code.minimumModuleDots) {
            t("This stock is too small for the configured QR payload and error correction.")
        }
        val qrDots = matrix.width * moduleDots
        val qrTop = margin + ((availableHeight - qrDots) / 2).coerceAtLeast(0)
        val modulePaint = Paint().apply { color = Color.BLACK }
        for (y in 0 until matrix.height) {
            for (x in 0 until matrix.width) {
                if (matrix[x, y]) {
                    canvas.drawRect(
                        (margin + x * moduleDots).toFloat(),
                        (qrTop + y * moduleDots).toFloat(),
                        (margin + (x + 1) * moduleDots).toFloat(),
                        (qrTop + (y + 1) * moduleDots).toFloat(),
                        modulePaint,
                    )
                }
            }
        }

        val textLeft = margin + qrDots + margin
        val textWidth = (width - textLeft - margin).coerceAtLeast(0)
        if (textWidth > 0) {
            val compactIdentityLabel = height <= mmToDots(COMPACT_LABEL_HEIGHT_MM, dpi)
            val identityLines = labelTextLines(document, template.fields, compactIdentityLabel)
            val hasCodeLine = identityLines.any { line -> line.role == LabelTextRole.Code }
            val lines = identityLines.map { line ->
                when (line.role) {
                    LabelTextRole.Code -> TextLine(
                        line.text,
                        textPaint(
                            primaryIdentityTextSize(height, compactIdentityLabel),
                            Typeface.BOLD,
                        ),
                        if (compactIdentityLabel) 0.26f else 0.2f,
                    )

                    LabelTextRole.HumanCode -> if (hasCodeLine) {
                        // The machine code is deliberately the smallest, last line once
                        // the editable record code carries the identity.
                        TextLine(
                            line.text,
                            textPaint(smallTextSize(height), Typeface.NORMAL),
                            0f,
                        )
                    } else {
                        TextLine(
                            line.text,
                            textPaint(
                                primaryIdentityTextSize(height, compactIdentityLabel),
                                Typeface.BOLD,
                            ),
                            if (compactIdentityLabel) 0.26f else 0.2f,
                        )
                    }

                    LabelTextRole.Name -> TextLine(
                        line.text,
                        textPaint(nameTextSize(height, compactIdentityLabel), Typeface.BOLD),
                        0.12f,
                    )

                    LabelTextRole.Kind -> TextLine(
                        line.text,
                        textPaint((height * 0.075f).coerceAtLeast(8f), Typeface.NORMAL),
                        0.1f,
                    )

                    LabelTextRole.Breadcrumb -> TextLine(
                        line.text,
                        textPaint(smallTextSize(height), Typeface.NORMAL),
                        0f,
                    )
                }
            }
            val textBlockHeight = lines.mapIndexed { index, line ->
                line.height +
                    if (index < lines.lastIndex) line.paint.fontSpacing * line.gapScale else 0f
            }.sum()
            var textTop = margin + ((availableHeight - textBlockHeight) / 2f).coerceAtLeast(0f)
            lines.forEachIndexed { index, line ->
                val baseline = textTop - line.paint.fontMetrics.ascent
                drawSingleLine(canvas, line.text, textLeft, baseline, textWidth, line.paint)
                textTop += line.height
                if (index < lines.lastIndex) {
                    textTop += line.paint.fontSpacing * line.gapScale
                }
            }
        }
        return bitmap
    }

    private data class TextLine(val text: String, val paint: Paint, val gapScale: Float) {
        val height: Float
            get() = paint.fontMetrics.descent - paint.fontMetrics.ascent
    }

    private fun drawSingleLine(
        canvas: Canvas,
        text: String,
        left: Int,
        baseline: Float,
        maximumWidth: Int,
        paint: Paint,
    ) {
        if (baseline + paint.fontMetrics.bottom > canvas.height) return
        val count = paint.breakText(text, true, maximumWidth.toFloat(), null)
        if (count == text.length) {
            canvas.drawText(text, left.toFloat(), baseline, paint)
            return
        }
        val suffix = "…"
        val suffixWidth = paint.measureText(suffix)
        val trimmed = paint.breakText(
            text,
            true,
            (maximumWidth - suffixWidth).coerceAtLeast(0f),
            null,
        )
        canvas.drawText(text.take(trimmed) + suffix, left.toFloat(), baseline, paint)
    }

    private fun textPaint(size: Float, style: Int): Paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.BLACK
        textSize = size
        typeface = Typeface.create(Typeface.SANS_SERIF, style)
    }

    private fun primaryIdentityTextSize(height: Int, compact: Boolean): Float =
        (height * if (compact) 0.22f else 0.16f).coerceAtLeast(12f)

    private fun nameTextSize(height: Int, compact: Boolean): Float =
        (height * if (compact) 0.17f else 0.105f).coerceAtLeast(10f)

    /** The smallest style this renderer uses; a machine code stays readable only by scan. */
    private fun smallTextSize(height: Int): Float = (height * 0.062f).coerceAtLeast(7f)

    private fun errorCorrection(value: String): ErrorCorrectionLevel = when (value.uppercase()) {
        "L" -> ErrorCorrectionLevel.L
        "M" -> ErrorCorrectionLevel.M
        "H" -> ErrorCorrectionLevel.H
        else -> ErrorCorrectionLevel.Q
    }

    private fun packMonochrome(bitmap: Bitmap, bytesPerRow: Int): ByteArray {
        val pixels = IntArray(bitmap.width * bitmap.height)
        bitmap.getPixels(pixels, 0, bitmap.width, 0, 0, bitmap.width, bitmap.height)
        val output = ByteArray(bytesPerRow * bitmap.height)
        for (y in 0 until bitmap.height) {
            for (x in 0 until bitmap.width) {
                val color = pixels[y * bitmap.width + x]
                val luminance = (
                    Color.red(color) * 299 +
                        Color.green(color) * 587 +
                        Color.blue(color) * 114
                    ) / 1000
                if (luminance < 128) {
                    val index = y * bytesPerRow + x / 8
                    output[index] = (output[index].toInt() or (0x80 ushr (x % 8))).toByte()
                }
            }
        }
        return output
    }

    private fun mmToDots(value: Double, dpi: Int): Int =
        (value * dpi / MILLIMETRES_PER_INCH).roundToInt().coerceAtLeast(1)

    private const val MILLIMETRES_PER_INCH = 25.4
    private const val COMPACT_LABEL_HEIGHT_MM = 16.0
}
