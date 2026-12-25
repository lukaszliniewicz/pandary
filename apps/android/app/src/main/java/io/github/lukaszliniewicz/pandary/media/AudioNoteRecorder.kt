package io.github.lukaszliniewicz.pandary.media

import android.content.Context
import android.media.MediaRecorder
import android.os.Build
import android.os.SystemClock
import android.util.Log
import io.github.lukaszliniewicz.pandary.text.t
import java.io.File

private const val VOICE_DIAGNOSTICS_TAG = "PandaryVoice"

private fun Throwable.contentFreeDiagnosticMessage(file: File?): String {
    var value = message.orEmpty().replace('\n', ' ')
    file?.let { output ->
        value = value
            .replace(output.absolutePath, "<audio-file>")
            .replace(
                runCatching {
                    output.canonicalPath
                }.getOrDefault(output.absolutePath),
                "<audio-file>",
            )
    }
    return value.take(160)
}

private fun logVoiceRecorderDiagnostic(
    stage: String,
    startedAt: Long,
    file: File?,
    fileByteLength: Long,
    cleanup: Boolean,
    error: Throwable? = null,
) {
    val recorderElapsedMs = (SystemClock.elapsedRealtime() - startedAt).coerceAtLeast(0L)
    val exception = error?.let {
        "${it::class.java.simpleName}:${it.contentFreeDiagnosticMessage(file)}"
    } ?: "none"
    val message = "voice stage=$stage recorderElapsedMs=$recorderElapsedMs " +
        "fileBytesBeforeCleanup=$fileByteLength " +
        "cleanup=$cleanup exception=$exception"
    if (error ==
        null
    ) {
        Log.d(VOICE_DIAGNOSTICS_TAG, message)
    } else {
        Log.w(VOICE_DIAGNOSTICS_TAG, message)
    }
}

class AudioNoteRecorder(private val context: Context) {
    private var recorder: MediaRecorder? = null
    private var outputFile: File? = null

    val isRecording: Boolean
        get() = recorder != null

    fun start(file: File): Result<Unit> {
        val startedAt = SystemClock.elapsedRealtime()
        return runCatching {
            check(recorder == null) { t("A spoken note is already being recorded.") }
            file.parentFile?.mkdirs()
            if (file.exists()) file.delete()
            val nextRecorder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                MediaRecorder(context)
            } else {
                @Suppress("DEPRECATION")
                MediaRecorder()
            }
            recorder = nextRecorder
            outputFile = file
            nextRecorder.apply {
                setAudioSource(MediaRecorder.AudioSource.MIC)
                setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
                setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
                setAudioEncodingBitRate(96_000)
                setAudioSamplingRate(44_100)
                setOutputFile(file.absolutePath)
                prepare()
                start()
            }
            Unit
        }.onSuccess {
            logVoiceRecorderDiagnostic(
                stage = "start-success",
                startedAt = startedAt,
                file = file,
                fileByteLength = file.length(),
                cleanup = false,
            )
        }.onFailure { error ->
            val fileByteLength = file.length()
            release(deleteOutput = true)
            logVoiceRecorderDiagnostic(
                stage = "start-failure",
                startedAt = startedAt,
                file = file,
                fileByteLength = fileByteLength,
                cleanup = true,
                error = error,
            )
        }
    }

    fun stop(): Result<File> {
        val startedAt = SystemClock.elapsedRealtime()
        val file = outputFile
        return runCatching {
            val activeRecorder = checkNotNull(recorder) { t("No spoken note is being recorded.") }
            val output = checkNotNull(file)
            activeRecorder.stop()
            output
        }.also { result ->
            val failed = result.isFailure
            val fileByteLength = file?.length() ?: 0L
            release(deleteOutput = failed)
            logVoiceRecorderDiagnostic(
                stage = if (failed) "stop-failure" else "stop-success",
                startedAt = startedAt,
                file = file,
                fileByteLength = fileByteLength,
                cleanup = failed,
                error = result.exceptionOrNull(),
            )
        }
    }

    fun cancel() {
        runCatching { recorder?.stop() }
        release(deleteOutput = true)
    }

    private fun release(deleteOutput: Boolean) {
        runCatching { recorder?.reset() }
        runCatching { recorder?.release() }
        recorder = null
        if (deleteOutput) outputFile?.delete()
        outputFile = null
    }
}
