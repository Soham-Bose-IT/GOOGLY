package com.example.googly

import android.content.Context
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.util.Base64
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

data class ChatMessage(
    val role: String,
    val content: String
)

data class ConversationItem(
    val id: Int,
    val title: String,
    val messageCount: Int
)

data class PendingAttachment(
    val name: String,
    val mimeType: String,
    val base64Data: String
)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme {
                GooglyRoot()
            }
        }
    }
}

private val NavyDark = Color(0xFF0F172A)
private val BrandBlue = Color(0xFF0284C7)
private val BgLight = Color(0xFFF1F5F9)
private val BubbleUser = Color(0xFF0284C7)
private val BubbleAi = Color.White
private val StatusGreen = Color(0xFF22C55E)
private val StatusRed = Color(0xFFEF4444)

@Composable
fun GooglyApp() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val drawerState = rememberDrawerState(initialValue = DrawerValue.Closed)
    val listState = rememberLazyListState()

    val prefs = remember { context.getSharedPreferences("googly_settings", Context.MODE_PRIVATE) }
    var serverUrl by remember { mutableStateOf(prefs.getString("server_url", "http://127.0.0.1:8000") ?: "http://127.0.0.1:8000") }
    var isConnected by remember { mutableStateOf(false) }
    var showServerDialog by remember { mutableStateOf(false) }
    var tempUrl by remember { mutableStateOf(serverUrl) }
    var geminiApiKey by remember { mutableStateOf(prefs.getString("gemini_api_key", "") ?: "") }
    var tempApiKey by remember { mutableStateOf(geminiApiKey) }
    var conversations by remember { mutableStateOf(listOf<ConversationItem>()) }
    var currentConvId by remember { mutableStateOf<Int?>(null) }
    var messages by remember { mutableStateOf(listOf<ChatMessage>()) }
    var inputText by remember { mutableStateOf("") }
    var isLoading by remember { mutableStateOf(false) }
    var pendingAttachment by remember { mutableStateOf<PendingAttachment?>(null) }
    var attachError by remember { mutableStateOf<String?>(null) }

    val filePicker = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument()
    ) { uri: Uri? ->
        if (uri != null) {
            scope.launch {
                val loaded = withContext(Dispatchers.IO) { readAttachmentFromUri(context, uri) }
                if (loaded != null) {
                    pendingAttachment = loaded
                    attachError = null
                } else {
                    attachError = "Could not read that file (max 15 MB)."
                }
            }
        }
    }

    fun refreshConnectionAndHistory() {
        scope.launch {
            val laptopOk = checkServerHealth(serverUrl)
            isConnected = laptopOk || geminiApiKey.isNotBlank()
            if (laptopOk) {
                conversations = fetchConversations(serverUrl)
            }
        }
    }

    fun startNewChat() {
        currentConvId = null
        messages = emptyList()
        pendingAttachment = null
        attachError = null
        scope.launch { drawerState.close() }
    }

    fun openConversation(conv: ConversationItem) {
        currentConvId = conv.id
        pendingAttachment = null
        attachError = null
        scope.launch {
            drawerState.close()
            isLoading = true
            messages = fetchConversationMessages(serverUrl, conv.id)
            isLoading = false
        }
    }

    fun removeConversation(conv: ConversationItem) {
        scope.launch {
            if (deleteConversation(serverUrl, conv.id)) {
                conversations = fetchConversations(serverUrl)
                if (currentConvId == conv.id) {
                    currentConvId = null
                    messages = emptyList()
                }
            }
        }
    }

    fun sendMessage(text: String) {
        val trimmed = text.trim()
        val att = pendingAttachment
        if ((trimmed.isEmpty() && att == null) || isLoading) return

        val displayMsg = when {
            att != null && trimmed.isNotEmpty() -> "[Attached: ${att.name}]\n$trimmed"
            att != null -> "[Attached: ${att.name}]"
            else -> trimmed
        }

        inputText = ""
        pendingAttachment = null
        attachError = null
        messages = messages + ChatMessage(role = "user", content = displayMsg)
        isLoading = true

        scope.launch {
            val laptopOk = checkServerHealth(serverUrl)
            if (laptopOk) {
                val result = sendChatRequest(serverUrl, trimmed, currentConvId, att)
                isLoading = false
                if (result.conversationId != null) {
                    currentConvId = result.conversationId
                }
                messages = messages + ChatMessage(role = "assistant", content = result.reply)
                if (result.isNetworkOk) {
                    isConnected = true
                    conversations = fetchConversations(serverUrl)
                } else {
                    isConnected = geminiApiKey.isNotBlank()
                }
            } else {
                val priorHistory = messages.dropLast(1)
                val cloudReply = DirectGeminiClient.ask(geminiApiKey, priorHistory, trimmed, att)
                isLoading = false
                isConnected = geminiApiKey.isNotBlank()
                messages = messages + ChatMessage(role = "assistant", content = cloudReply)
            }
        }
    }

    LaunchedEffect(Unit) {
        refreshConnectionAndHistory()
    }

    LaunchedEffect(messages.size) {
        if (messages.isNotEmpty()) {
            listState.animateScrollToItem(messages.size - 1)
        }
    }

    ModalNavigationDrawer(
        drawerState = drawerState,
        drawerContent = {
            ModalDrawerSheet(
                drawerContainerColor = NavyDark,
                drawerContentColor = Color.White,
                modifier = Modifier.width(290.dp)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(16.dp)
                ) {
                    Text(
                        text = "GOOGLY Chats",
                        fontSize = 20.sp,
                        fontWeight = FontWeight.Bold,
                        color = Color.White
                    )
                    Spacer(modifier = Modifier.height(14.dp))

                    Button(
                        onClick = { startNewChat() },
                        colors = ButtonDefaults.buttonColors(containerColor = BrandBlue),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text(
                            text = "+",
                            color = Color.White,
                            fontSize = 20.sp,
                            fontWeight = FontWeight.Bold
                        )
                        Spacer(modifier = Modifier.width(8.dp))
                        Text("New Chat", color = Color.White, fontWeight = FontWeight.SemiBold)
                    }

                    Spacer(modifier = Modifier.height(16.dp))
                    Text(
                        text = "RECENT CHATS",
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold,
                        color = Color(0xFF94A3B8)
                    )
                    Spacer(modifier = Modifier.height(8.dp))

                    if (conversations.isEmpty()) {
                        Text(
                            text = if (isConnected) "No saved chats yet." else "Connect to server to load history.",
                            fontSize = 13.sp,
                            color = Color(0xFF94A3B8),
                            modifier = Modifier.padding(vertical = 8.dp)
                        )
                    } else {
                        LazyColumn(
                            modifier = Modifier.weight(1f),
                            verticalArrangement = Arrangement.spacedBy(6.dp)
                        ) {
                            items(conversations, key = { it.id }) { conv ->
                                val selected = conv.id == currentConvId
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .clip(RoundedCornerShape(10.dp))
                                        .background(if (selected) Color(0xFF1E293B) else Color.Transparent)
                                        .clickable { openConversation(conv) }
                                        .padding(horizontal = 10.dp, vertical = 8.dp)
                                ) {
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(
                                            text = conv.title,
                                            color = Color.White,
                                            fontSize = 14.sp,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis
                                        )
                                        Text(
                                            text = "${conv.messageCount} messages",
                                            color = Color(0xFF94A3B8),
                                            fontSize = 11.sp
                                        )
                                    }
                                    IconButton(
                                        onClick = { removeConversation(conv) },
                                        modifier = Modifier.size(32.dp)
                                    ) {
                                        Text(
                                            text = "×",
                                            color = Color(0xFF94A3B8),
                                            fontSize = 18.sp,
                                            fontWeight = FontWeight.Bold
                                        )
                                    }
                                }
                            }
                        }
                    }

                    Spacer(modifier = Modifier.height(8.dp))
                    Text(
                        text = "Saved memories stay shared across all chats.",
                        fontSize = 11.sp,
                        color = Color(0xFF64748B)
                    )
                }
            }
        }
    ) {
        Scaffold(
            topBar = {
                Surface(color = NavyDark, shadowElevation = 4.dp) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .statusBarsPadding()
                            .padding(horizontal = 8.dp, vertical = 10.dp)
                    ) {
                        IconButton(onClick = {
                            scope.launch {
                                if (isConnected) {
                                    conversations = fetchConversations(serverUrl)
                                }
                                drawerState.open()
                            }
                        }) {
                            Text(
                                text = "≡",
                                color = Color.White,
                                fontSize = 24.sp,
                                fontWeight = FontWeight.Bold
                            )
                        }

                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .size(36.dp)
                                .clip(CircleShape)
                                .background(BrandBlue)
                        ) {
                            Text(
                                text = "G",
                                color = Color.White,
                                fontWeight = FontWeight.Bold,
                                fontSize = 18.sp
                            )
                        }

                        Spacer(modifier = Modifier.width(10.dp))

                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "GOOGLY",
                                color = Color.White,
                                fontWeight = FontWeight.Bold,
                                fontSize = 17.sp
                            )
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Box(
                                    modifier = Modifier
                                        .size(8.dp)
                                        .clip(CircleShape)
                                        .background(if (isConnected) StatusGreen else StatusRed)
                                )
                                Spacer(modifier = Modifier.width(5.dp))
                                Text(
                                    text = if (isConnected) "Connected" else "Server offline",
                                    color = Color(0xFFCBD5E1),
                                    fontSize = 11.sp
                                )
                            }
                        }

                        IconButton(onClick = { startNewChat() }) {
                            Text(
                                text = "+",
                                color = Color(0xFF38BDF8),
                                fontSize = 24.sp,
                                fontWeight = FontWeight.Bold
                            )
                        }

                        TextButton(onClick = {
                            tempUrl = serverUrl
                            showServerDialog = true
                        }) {
                            Text(
                                text = "Server",
                                color = Color(0xFF38BDF8),
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 13.sp
                            )
                        }
                    }
                }
            },
            bottomBar = {
                Surface(color = Color.White, shadowElevation = 6.dp) {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .navigationBarsPadding()
                            .padding(horizontal = 10.dp, vertical = 8.dp)
                    ) {
                        if (pendingAttachment != null) {
                            Surface(
                                color = Color(0xFFE0F2FE),
                                shape = RoundedCornerShape(12.dp),
                                modifier = Modifier.padding(bottom = 6.dp)
                            ) {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp)
                                ) {
                                    Text(
                                        text = "Attached: ${pendingAttachment!!.name}",
                                        fontSize = 12.sp,
                                        color = NavyDark,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                        modifier = Modifier.weight(1f, fill = false)
                                    )
                                    Spacer(modifier = Modifier.width(8.dp))
                                    Text(
                                        text = "×",
                                        fontSize = 16.sp,
                                        fontWeight = FontWeight.Bold,
                                        color = StatusRed,
                                        modifier = Modifier.clickable { pendingAttachment = null }
                                    )
                                }
                            }
                        }

                        if (attachError != null) {
                            Text(
                                text = attachError!!,
                                fontSize = 11.sp,
                                color = StatusRed,
                                modifier = Modifier.padding(bottom = 4.dp)
                            )
                        }

                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            IconButton(
                                onClick = {
                                    filePicker.launch(
                                        arrayOf(
                                            "image/*",
                                            "application/pdf",
                                            "text/*",
                                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                            "application/vnd.ms-excel",
                                            "application/json"
                                        )
                                    )
                                },
                                modifier = Modifier.size(40.dp)
                            ) {
                                Text(
                                    text = "📎",
                                    fontSize = 20.sp
                                )
                            }

                            OutlinedTextField(
                                value = inputText,
                                onValueChange = { inputText = it },
                                placeholder = { Text("Ask GOOGLY or attach a file...", fontSize = 14.sp) },
                                shape = RoundedCornerShape(24.dp),
                                singleLine = false,
                                maxLines = 4,
                                modifier = Modifier.weight(1f),
                                colors = OutlinedTextFieldDefaults.colors(
                                    focusedBorderColor = BrandBlue,
                                    unfocusedBorderColor = Color(0xFFCBD5E1)
                                )
                            )
                            Spacer(modifier = Modifier.width(8.dp))
                            Button(
                                onClick = { sendMessage(inputText) },
                                enabled = (inputText.isNotBlank() || pendingAttachment != null) && !isLoading,
                                shape = CircleShape,
                                colors = ButtonDefaults.buttonColors(containerColor = NavyDark),
                                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp)
                            ) {
                                Text("Send", color = Color.White, fontSize = 13.sp)
                            }
                        }
                    }
                }
            },
            containerColor = BgLight
        ) { innerPadding ->
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(innerPadding)
            ) {
                if (messages.isEmpty() && !isLoading) {
                    Column(
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.Center,
                        modifier = Modifier
                            .fillMaxSize()
                            .padding(24.dp)
                    ) {
                        Text(
                            text = "Hey! I'm GOOGLY",
                            fontSize = 24.sp,
                            fontWeight = FontWeight.Bold,
                            color = NavyDark
                        )
                        Spacer(modifier = Modifier.height(6.dp))
                        Text(
                            text = "Multi-chat history, shared memory, images, PDFs & Excel.",
                            fontSize = 13.sp,
                            color = Color(0xFF64748B)
                        )
                        Spacer(modifier = Modifier.height(20.dp))

                        val suggestions = listOf(
                            "Search today's top tech news",
                            "Explain neural networks simply",
                            "What do you remember about me?"
                        )
                        suggestions.forEach { tip ->
                            Surface(
                                shape = RoundedCornerShape(20.dp),
                                color = Color.White,
                                shadowElevation = 1.dp,
                                modifier = Modifier
                                    .padding(vertical = 5.dp)
                                    .clickable { sendMessage(tip) }
                            ) {
                                Text(
                                    text = tip,
                                    color = BrandBlue,
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.Medium,
                                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp)
                                )
                            }
                        }
                    }
                } else {
                    LazyColumn(
                        state = listState,
                        contentPadding = PaddingValues(12.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                        modifier = Modifier.fillMaxSize()
                    ) {
                        items(messages) { msg ->
                            val isUser = msg.role == "user"
                            Row(
                                horizontalArrangement = if (isUser) Arrangement.End else Arrangement.Start,
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Surface(
                                    color = if (isUser) BubbleUser else BubbleAi,
                                    shape = RoundedCornerShape(
                                        topStart = 16.dp,
                                        topEnd = 16.dp,
                                        bottomStart = if (isUser) 16.dp else 4.dp,
                                        bottomEnd = if (isUser) 4.dp else 16.dp
                                    ),
                                    shadowElevation = 1.dp,
                                    modifier = Modifier.widthIn(max = 290.dp)
                                ) {
                                    if (isUser) {
                                        Text(
                                            text = AnnotatedString(msg.content),
                                            color = Color.White,
                                            fontSize = 14.sp,
                                            lineHeight = 20.sp,
                                            modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp)
                                        )
                                    } else {
                                        RichAiMessageContent(
                                            raw = msg.content,
                                            formatText = ::formatMarkdown
                                        )
                                    }
                                }
                            }
                        }

                        if (isLoading) {
                            item {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    modifier = Modifier.padding(start = 6.dp, top = 4.dp)
                                ) {
                                    CircularProgressIndicator(
                                        strokeWidth = 2.dp,
                                        color = BrandBlue,
                                        modifier = Modifier.size(16.dp)
                                    )
                                    Spacer(modifier = Modifier.width(8.dp))
                                    Text("Thinking...", fontSize = 13.sp, color = Color(0xFF64748B))
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if (showServerDialog) {
        AlertDialog(
            onDismissRequest = { showServerDialog = false },
            title = { Text("Backend Server URL") },
            text = {
                Column {
                    Text(
                        text = "Leave Server URL as-is for 24x7 phone mode (just paste your Gemini API key below), or enter your laptop's http:// IP when using PDF/PPT tools.",
                        fontSize = 12.sp,
                        color = Color(0xFF64748B)
                    )
                    Spacer(modifier = Modifier.height(10.dp))
                    OutlinedTextField(
                        value = tempUrl,
                        onValueChange = { tempUrl = it },
                        label = { Text("Server URL") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    Spacer(modifier = Modifier.height(10.dp))
                    OutlinedTextField(
                        value = tempApiKey,
                        onValueChange = { tempApiKey = it },
                        label = { Text("Gemini API Key (for 24x7 phone mode)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                }
            },
            confirmButton = {
                Button(onClick = {serverUrl = tempUrl.trim().trimEnd('/')
                    prefs.edit().putString("server_url", serverUrl).apply()
                    geminiApiKey = tempApiKey.trim()
                    prefs.edit().putString("gemini_api_key", geminiApiKey).apply()
                    showServerDialog = false
                    refreshConnectionAndHistory()
                }) {
                    Text("Save")
                }
            },
            dismissButton = {
                TextButton(onClick = { showServerDialog = false }) {
                    Text("Cancel")
                }
            }
        )
    }
}

private fun readAttachmentFromUri(context: Context, uri: Uri): PendingAttachment? {
    return try {
        val resolver = context.contentResolver
        var fileName = "attachment"
        resolver.query(uri, null, null, null, null)?.use { cursor ->
            val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (idx >= 0 && cursor.moveToFirst()) {
                fileName = cursor.getString(idx) ?: "attachment"
            }
        }
        val bytes = resolver.openInputStream(uri)?.use { it.readBytes() } ?: return null
        if (bytes.size > 15 * 1024 * 1024) return null
        val mime = resolver.getType(uri) ?: "application/octet-stream"
        val b64 = Base64.encodeToString(bytes, Base64.NO_WRAP)
        PendingAttachment(name = fileName, mimeType = mime, base64Data = b64)
    } catch (_: Exception) {
        null
    }
}

private data class ChatSendResult(
    val reply: String,
    val conversationId: Int?,
    val isNetworkOk: Boolean
)

private suspend fun checkServerHealth(baseUrl: String): Boolean = withContext(Dispatchers.IO) {
    try {
        val conn = (URL("$baseUrl/health").openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 5000
            readTimeout = 5000
        }
        val code = conn.responseCode
        conn.disconnect()
        code in 200..299
    } catch (_: Exception) {
        false
    }
}

private suspend fun fetchConversations(baseUrl: String): List<ConversationItem> =
    withContext(Dispatchers.IO) {
        try {
            val conn = (URL("$baseUrl/conversations").openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 6000
                readTimeout = 6000
            }
            val body = conn.inputStream.bufferedReader().readText()
            conn.disconnect()
            val arr = JSONObject(body).optJSONArray("conversations") ?: JSONArray()
            val list = mutableListOf<ConversationItem>()
            for (i in 0 until arr.length()) {
                val obj = arr.getJSONObject(i)
                list.add(
                    ConversationItem(
                        id = obj.getInt("id"),
                        title = obj.optString("title", "Chat"),
                        messageCount = obj.optInt("message_count", 0)
                    )
                )
            }
            list
        } catch (_: Exception) {
            emptyList()
        }
    }

private suspend fun fetchConversationMessages(
    baseUrl: String,
    convId: Int
): List<ChatMessage> = withContext(Dispatchers.IO) {
    try {
        val conn =
            (URL("$baseUrl/conversations/$convId/messages").openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 6000
                readTimeout = 8000
            }
        val body = conn.inputStream.bufferedReader().readText()
        conn.disconnect()
        val arr = JSONObject(body).optJSONArray("messages") ?: JSONArray()
        val list = mutableListOf<ChatMessage>()
        for (i in 0 until arr.length()) {
            val obj = arr.getJSONObject(i)
            list.add(
                ChatMessage(
                    role = obj.optString("role", "assistant"),
                    content = obj.optString("content", "")
                )
            )
        }
        list
    } catch (_: Exception) {
        listOf(ChatMessage("assistant", "Could not load messages for this chat."))
    }
}

private suspend fun deleteConversation(baseUrl: String, convId: Int): Boolean =
    withContext(Dispatchers.IO) {
        try {
            val conn =
                (URL("$baseUrl/conversations/$convId").openConnection() as HttpURLConnection).apply {
                    requestMethod = "DELETE"
                    connectTimeout = 5000
                    readTimeout = 5000
                }
            val code = conn.responseCode
            conn.disconnect()
            code in 200..299
        } catch (_: Exception) {
            false
        }
    }

private suspend fun sendChatRequest(
    baseUrl: String,
    message: String,
    conversationId: Int?,
    attachment: PendingAttachment?
): ChatSendResult = withContext(Dispatchers.IO) {
    try {
        val conn = (URL("$baseUrl/chat").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            doOutput = true
            setRequestProperty("Content-Type", "application/json")
            connectTimeout = 10000
            readTimeout = 90000
        }
        val payload = JSONObject().put("message", message)
        if (conversationId != null) {
            payload.put("conversation_id", conversationId)
        }
        if (attachment != null) {
            payload.put("attachment_base64", attachment.base64Data)
            payload.put("attachment_mime", attachment.mimeType)
            payload.put("attachment_name", attachment.name)
        }
        conn.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }

        val stream = if (conn.responseCode in 200..299) conn.inputStream else conn.errorStream
        val body = stream?.bufferedReader()?.readText().orEmpty()
        val code = conn.responseCode
        conn.disconnect()

        if (code in 200..299) {
            val json = JSONObject(body)
            ChatSendResult(
                reply = json.optString("reply", "(No reply)"),
                conversationId = if (json.has("conversation_id")) json.getInt("conversation_id") else conversationId,
                isNetworkOk = true
            )
        } else {
            ChatSendResult(
                reply = "Server error ($code): $body",
                conversationId = conversationId,
                isNetworkOk = true
            )
        }
    } catch (e: Exception) {
        ChatSendResult(
            reply = "Connection error: ${e.message}. Make sure 'py my_ai_pro.py --server' is running on your laptop.",
            conversationId = conversationId,
            isNetworkOk = false
        )
    }
}
private fun formatMarkdown(raw: String): AnnotatedString = buildAnnotatedString {
    val lines = raw.lines()
    lines.forEachIndexed { idx, original ->
        val trimmed = original.trim()
        if (trimmed == "---" || trimmed == "***") {
            if (idx < lines.lastIndex) append("\n")
            return@forEachIndexed
        }
        when {
            trimmed.startsWith("### ") || trimmed.startsWith("## ") || trimmed.startsWith("# ") -> {
                val heading = trimmed.replace(Regex("^#+\\s+"), "")
                val start = length
                appendInlineMarkdown(heading.replace("**", ""))
                addStyle(
                    SpanStyle(fontWeight = FontWeight.Bold, fontSize = 15.5.sp, color = NavyDark),
                    start = start,
                    end = length
                )
            }
            trimmed.startsWith("* ") || trimmed.startsWith("- ") -> {
                append("•  ")
                appendInlineMarkdown(trimmed.drop(2).trim())
            }
            else -> appendInlineMarkdown(original)
        }
        if (idx < lines.lastIndex) append("\n")
    }
}

private fun AnnotatedString.Builder.appendInlineMarkdown(text: String) {
    val tokenRegex = Regex("(\\*\\*[^*]+\\*\\*|\\*[^*]+\\*|`[^`]+`)")
    var cursor = 0
    for (match in tokenRegex.findAll(text)) {
        if (match.range.first > cursor) {
            append(text.substring(cursor, match.range.first))
        }
        val tok = match.value
        val start = length
        when {
            tok.startsWith("**") && tok.endsWith("**") -> {
                append(tok.substring(2, tok.length - 2))
                addStyle(SpanStyle(fontWeight = FontWeight.Bold), start, length)
            }
            tok.startsWith("*") && tok.endsWith("*") -> {
                append(tok.substring(1, tok.length - 1))
                addStyle(SpanStyle(fontStyle = FontStyle.Italic), start, length)
            }
            tok.startsWith("`") && tok.endsWith("`") -> {
                append(tok.substring(1, tok.length - 1))
                addStyle(
                    SpanStyle(fontFamily = FontFamily.Monospace, background = Color(0xFFE2E8F0)),
                    start,
                    length
                )
            }
            else -> append(tok)
        }
        cursor = match.range.last + 1
    }
    if (cursor < text.length) {
        append(text.substring(cursor))
    }
}