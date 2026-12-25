package com.example.googly

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

object DirectGeminiClient {
    private const val MODEL = "gemini-3.1-flash-lite"

    private const val SYSTEM_PROMPT = """
        You are GOOGLY, a sharp, warm, friendly personal AI agent.
        When asked who you are, introduce yourself as GOOGLY, a personal AI agent.
        Reply clearly and concisely. Match the user's language/style (English, Hinglish, or Bengali).
        Use clean Markdown formatting (headings, bold, bullets, code) when helpful.
    """

    suspend fun ask(
        apiKey: String,
        history: List<ChatMessage>,
        userMessage: String,
        attachment: PendingAttachment?
    ): String = withContext(Dispatchers.IO) {
        val cleanKey = apiKey.trim()
        if (cleanKey.isEmpty()) {
            return@withContext "Please add your Gemini API key once inside Server settings to chat 24x7 without your laptop."
        }

        val endpoint =
            "https://generativelanguage.googleapis.com/v1beta/models/$MODEL:generateContent?key=$cleanKey"

        val contents = JSONArray()
        history.takeLast(12).forEach { msg ->
            val role = if (msg.role == "user") "user" else "model"
            val parts = JSONArray().put(JSONObject().put("text", msg.content))
            contents.put(JSONObject().put("role", role).put("parts", parts))
        }

        val userParts = JSONArray()
        if (attachment != null &&
            (attachment.mimeType.startsWith("image/") || attachment.mimeType == "application/pdf")
        ) {
            userParts.put(
                JSONObject().put(
                    "inline_data",
                    JSONObject()
                        .put("mime_type", attachment.mimeType)
                        .put("data", attachment.base64Data)
                )
            )
        }
        userParts.put(
            JSONObject().put(
                "text",
                userMessage.ifBlank { "Please analyze the attached file." }
            )
        )
        contents.put(JSONObject().put("role", "user").put("parts", userParts))

        val payload = JSONObject()
            .put(
                "system_instruction",
                JSONObject().put("parts", JSONArray().put(JSONObject().put("text", SYSTEM_PROMPT)))
            )
            .put("contents", contents)

        var lastErr = ""
        for (attempt in 1..3) {
            try {
                val conn = (URL(endpoint).openConnection() as HttpURLConnection).apply {
                    requestMethod = "POST"
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json")
                    connectTimeout = 15000
                    readTimeout = 60000
                }
                conn.outputStream.use {
                    it.write(payload.toString().toByteArray(Charsets.UTF_8))
                }

                val code = conn.responseCode
                val stream = if (code in 200..299) conn.inputStream else conn.errorStream
                val body = stream?.bufferedReader()?.readText().orEmpty()
                conn.disconnect()

                if (code in 200..299) {
                    val json = JSONObject(body)
                    val candidates = json.optJSONArray("candidates")
                    val text = candidates
                        ?.optJSONObject(0)
                        ?.optJSONObject("content")
                        ?.optJSONArray("parts")
                        ?.optJSONObject(0)
                        ?.optString("text")
                        .orEmpty()
                    return@withContext text.ifBlank { "(Empty response from Gemini)" }
                }

                lastErr = "Gemini HTTP $code: $body"
                if (code == 503 && attempt < 3) {
                    delay(2000L)
                    continue
                }
                return@withContext lastErr
            } catch (e: Exception) {
                lastErr = "Connection error: ${e.message}"
                if (attempt < 3) {
                    delay(1500L)
                }
            }
        }
        lastErr
    }
}