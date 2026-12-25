package com.example.googly

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.net.HttpURLConnection
import java.net.URL

private val IMAGE_MD_PATTERN = Regex("\\!\\[([^\\]]*)\\]\\((https?://[^)\\s]+)\\)")

private sealed class MsgPart {
    data class TextPart(val text: String) : MsgPart()
    data class ImagePart(val alt: String, val url: String) : MsgPart()
}

private fun splitMessageParts(raw: String): List<MsgPart> {
    val parts = mutableListOf<MsgPart>()
    var cursor = 0
    for (match in IMAGE_MD_PATTERN.findAll(raw)) {
        if (match.range.first > cursor) {
            val chunk = raw.substring(cursor, match.range.first).trim()
            if (chunk.isNotEmpty()) parts.add(MsgPart.TextPart(chunk))
        }
        val alt = match.groupValues[1].trim()
        val url = match.groupValues[2].trim()
        parts.add(MsgPart.ImagePart(alt = alt, url = url))
        cursor = match.range.last + 1
    }
    if (cursor < raw.length) {
        val tail = raw.substring(cursor).trim()
        if (tail.isNotEmpty()) parts.add(MsgPart.TextPart(tail))
    }
    return parts
}

@Composable
fun RichAiMessageContent(
    raw: String,
    formatText: (String) -> AnnotatedString
) {
    val parts = remember(raw) { splitMessageParts(raw) }
    Column(modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
        if (parts.isEmpty()) {
            Text(
                text = formatText(raw),
                color = Color(0xFF0F172A),
                fontSize = 14.sp,
                lineHeight = 20.sp
            )
            return@Column
        }
        parts.forEachIndexed { idx, part ->
            if (idx > 0) Spacer(modifier = Modifier.height(8.dp))
            when (part) {
                is MsgPart.TextPart -> {
                    Text(
                        text = formatText(part.text),
                        color = Color(0xFF0F172A),
                        fontSize = 14.sp,
                        lineHeight = 20.sp
                    )
                }
                is MsgPart.ImagePart -> {
                    RemoteChatImage(url = part.url, caption = part.alt)
                }
            }
        }
    }
}

@Composable
private fun RemoteChatImage(url: String, caption: String) {
    var bitmap by remember(url) { mutableStateOf<Bitmap?>(null) }
    var failed by remember(url) { mutableStateOf(false) }

    LaunchedEffect(url) {
        bitmap = null
        failed = false
        val loaded = withContext(Dispatchers.IO) { downloadBitmap(url) }
        if (loaded != null) bitmap = loaded else failed = true
    }

    Column(modifier = Modifier.fillMaxWidth()) {
        val bmp = bitmap
        when {
            bmp != null -> {
                Image(
                    bitmap = bmp.asImageBitmap(),
                    contentDescription = caption,
                    contentScale = ContentScale.Fit,
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 120.dp, max = 260.dp)
                        .clip(RoundedCornerShape(10.dp))
                )
            }
            failed -> {
                Text(
                    text = "(Image couldn't load: $url)",
                    color = Color(0xFF64748B),
                    fontSize = 11.sp,
                    fontStyle = FontStyle.Italic
                )
            }
            else -> {
                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(120.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(Color(0xFFE2E8F0))
                ) {
                    CircularProgressIndicator(
                        strokeWidth = 2.dp,
                        color = Color(0xFF2563EB),
                        modifier = Modifier.size(22.dp)
                    )
                }
            }
        }
        if (caption.isNotBlank() && bmp != null) {
            Spacer(modifier = Modifier.height(4.dp))
            Text(
                text = caption,
                color = Color(0xFF475569),
                fontSize = 11.sp
            )
        }
    }
}

private fun downloadBitmap(imageUrl: String): Bitmap? {
    return try {
        val conn = (URL(imageUrl).openConnection() as HttpURLConnection).apply {
            connectTimeout = 10000
            readTimeout = 15000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "Mozilla/5.0 (Android) GOOGLY/1.0")
        }
        if (conn.responseCode !in 200..299) {
            conn.disconnect()
            return null
        }
        val bytes = conn.inputStream.use { it.readBytes() }
        conn.disconnect()
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
    } catch (_: Exception) {
        null
    }
}