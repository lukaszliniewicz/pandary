package io.github.lukaszliniewicz.pandary.ui

import io.github.lukaszliniewicz.pandary.sync.PandaryApiException
import io.github.lukaszliniewicz.pandary.sync.PandaryPrinterApi
import java.io.IOException
import org.junit.Assert.assertEquals
import org.junit.Test

class RefusedCredentialsTest {
    @Test
    fun aRightPasswordLeadsToTheCodeWithoutAnError() {
        assertEquals(
            CredentialAttemptState(codeRequired = true),
            refused(answer(403, PandaryPrinterApi.SECOND_FACTOR_REQUIRED), codeGiven = false),
        )
    }

    @Test
    fun aProblemWithTheCodeKeepsTheCodeStepOpen() {
        listOf(
            answer(401, PandaryPrinterApi.SECOND_FACTOR_WRONG),
            answer(429, null),
            IOException("offline"),
        ).forEach { error ->
            assertEquals(
                CredentialAttemptState(error = "why", codeRequired = true),
                refused(error, codeGiven = true),
            )
        }
    }

    @Test
    fun aWrongPasswordLeadsBackToThePassword() {
        assertEquals(
            CredentialAttemptState(error = "why"),
            refused(answer(401, null), codeGiven = true),
        )
        assertEquals(
            CredentialAttemptState(error = "why"),
            refused(IOException("offline"), codeGiven = false),
        )
    }

    private fun refused(error: Throwable, codeGiven: Boolean) =
        refusedCredentials(error, "why", codeGiven)

    private fun answer(status: Int, code: String?) =
        PandaryApiException(statusCode = status, message = "refused", errorCode = code)
}
