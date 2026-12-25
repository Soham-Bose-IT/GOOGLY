package com.example.googly

import android.content.Context
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import java.security.MessageDigest
import java.security.SecureRandom

private enum class GooglyStage {
    SPLASH,
    LOCK,
    WELCOME,
    CHAT
}

private const val AUTH_PREFS = "googly_auth_prefs"
private const val KEY_HASH = "password_hash"
private const val KEY_SALT = "password_salt"

private val AuthNavy = Color(0xFF0F172A)
private val AuthCard = Color(0xFF1E293B)
private val AuthCyan = Color(0xFF0284C7)
private val AuthSky = Color(0xFF38BDF8)
private val AuthAmber = Color(0xFFFBBF24)
private val AuthMuted = Color(0xFF94A3B8)
private val AuthError = Color(0xFFF87171)

@Composable
fun GooglyRoot() {
    var stage by remember { mutableStateOf(GooglyStage.SPLASH) }

    AnimatedContent(
        targetState = stage,
        transitionSpec = { fadeIn(tween(450)) togetherWith fadeOut(tween(350)) },
        label = "googly_stage"
    ) { current ->
        when (current) {
            GooglyStage.SPLASH -> GooglySplashScreen(
                subtitle = null,
                durationMs = 1900L,
                onFinished = { stage = GooglyStage.LOCK }
            )
            GooglyStage.LOCK -> GooglyPasswordScreen(
                onUnlocked = { stage = GooglyStage.WELCOME }
            )
            GooglyStage.WELCOME -> GooglySplashScreen(
                subtitle = "WELCOME",
                durationMs = 1800L,
                onFinished = { stage = GooglyStage.CHAT }
            )
            GooglyStage.CHAT -> GooglyApp()
        }
    }
}

@Composable
private fun GooglySplashScreen(
    subtitle: String?,
    durationMs: Long,
    onFinished: () -> Unit
) {
    var started by remember { mutableStateOf(false) }

    val logoScale by animateFloatAsState(
        targetValue = if (started) 1f else 0.45f,
        animationSpec = spring(
            dampingRatio = Spring.DampingRatioMediumBouncy,
            stiffness = Spring.StiffnessLow
        ),
        label = "logo_scale"
    )
    val textAlpha by animateFloatAsState(
        targetValue = if (started) 1f else 0f,
        animationSpec = tween(durationMillis = 700, delayMillis = 250, easing = FastOutSlowInEasing),
        label = "text_alpha"
    )
    val subAlpha by animateFloatAsState(
        targetValue = if (started) 1f else 0f,
        animationSpec = tween(durationMillis = 650, delayMillis = 550, easing = FastOutSlowInEasing),
        label = "sub_alpha"
    )

    val pulse = rememberInfiniteTransition(label = "pulse")
    val ringScale by pulse.animateFloat(
        initialValue = 1.0f,
        targetValue = 1.28f,
        animationSpec = infiniteRepeatable(
            animation = tween(1100, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "ring_scale"
    )
    val ringAlpha by pulse.animateFloat(
        initialValue = 0.55f,
        targetValue = 0f,
        animationSpec = infiniteRepeatable(
            animation = tween(1100, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "ring_alpha"
    )

    LaunchedEffect(Unit) {
        started = true
        delay(durationMs)
        onFinished()
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(
                Brush.verticalGradient(
                    listOf(Color(0xFF090F1D), AuthNavy, Color(0xFF111C33))
                )
            ),
        contentAlignment = Alignment.Center
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Box(contentAlignment = Alignment.Center) {
                Box(
                    modifier = Modifier
                        .size(128.dp)
                        .scale(ringScale)
                        .alpha(ringAlpha)
                        .border(2.5.dp, AuthAmber, CircleShape)
                )
                Image(
                    painter = painterResource(id = R.drawable.googly_logo),
                    contentDescription = "GOOGLY logo",
                    contentScale = ContentScale.Crop,
                    modifier = Modifier
                        .size(124.dp)
                        .scale(logoScale)
                        .clip(CircleShape)
                        .border(3.dp, AuthAmber.copy(alpha = 0.85f), CircleShape)
                )
            }

            Spacer(modifier = Modifier.height(26.dp))

            Text(
                text = "GOOGLY",
                fontSize = 30.sp,
                fontWeight = FontWeight.ExtraBold,
                letterSpacing = 6.sp,
                color = Color.White,
                modifier = Modifier.alpha(textAlpha)
            )

            if (subtitle != null) {
                Spacer(modifier = Modifier.height(10.dp))
                Text(
                    text = subtitle,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Bold,
                    letterSpacing = 5.sp,
                    color = AuthAmber,
                    modifier = Modifier.alpha(subAlpha)
                )
            }
        }
    }
}

@Composable
private fun GooglyPasswordScreen(onUnlocked: () -> Unit) {
    val context = LocalContext.current
    val hasSavedPassword = remember { hasPasswordSet(context) }

    var password by remember { mutableStateOf("") }
    var confirmPassword by remember { mutableStateOf("") }
    var errorMsg by remember { mutableStateOf("") }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(
                Brush.verticalGradient(
                    listOf(Color(0xFF090F1D), AuthNavy, Color(0xFF111C33))
                )
            )
            .padding(24.dp),
        contentAlignment = Alignment.Center
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(20.dp))
                .background(AuthCard)
                .border(1.dp, Color.White.copy(alpha = 0.1f), RoundedCornerShape(20.dp))
                .padding(24.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Image(
                painter = painterResource(id = R.drawable.googly_logo),
                contentDescription = "GOOGLY logo",
                contentScale = ContentScale.Crop,
                modifier = Modifier
                    .size(66.dp)
                    .clip(CircleShape)
                    .border(2.dp, AuthAmber.copy(alpha = 0.8f), CircleShape)
            )

            Text(
                text = if (hasSavedPassword) "Unlock GOOGLY" else "Create App Password",
                fontSize = 20.sp,
                fontWeight = FontWeight.Bold,
                color = Color.White
            )
            Text(
                text = if (hasSavedPassword)
                    "Enter your private password to continue."
                else
                    "Set a password once to protect your chats on this phone.",
                fontSize = 13.sp,
                color = AuthMuted,
                textAlign = TextAlign.Center
            )

            OutlinedTextField(
                value = password,
                onValueChange = {
                    password = it
                    errorMsg = ""
                },
                label = { Text(if (hasSavedPassword) "Password" else "New password") },
                singleLine = true,
                visualTransformation = PasswordVisualTransformation(),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = AuthSky,
                    unfocusedBorderColor = Color(0xFF475569),
                    focusedTextColor = Color.White,
                    unfocusedTextColor = Color.White,
                    focusedLabelColor = AuthSky,
                    unfocusedLabelColor = AuthMuted,
                    cursorColor = AuthAmber
                ),
                modifier = Modifier.fillMaxWidth()
            )

            if (!hasSavedPassword) {
                OutlinedTextField(
                    value = confirmPassword,
                    onValueChange = {
                        confirmPassword = it
                        errorMsg = ""
                    },
                    label = { Text("Confirm password") },
                    singleLine = true,
                    visualTransformation = PasswordVisualTransformation(),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = AuthSky,
                        unfocusedBorderColor = Color(0xFF475569),
                        focusedTextColor = Color.White,
                        unfocusedTextColor = Color.White,
                        focusedLabelColor = AuthSky,
                        unfocusedLabelColor = AuthMuted,
                        cursorColor = AuthAmber
                    ),
                    modifier = Modifier.fillMaxWidth()
                )
            }

            if (errorMsg.isNotEmpty()) {
                Text(
                    text = errorMsg,
                    fontSize = 12.5.sp,
                    color = AuthError,
                    textAlign = TextAlign.Center
                )
            }

            Spacer(modifier = Modifier.height(4.dp))

            Button(
                onClick = {
                    if (!hasSavedPassword) {
                        when {
                            password.length < 4 -> errorMsg = "Use at least 4 characters."
                            password != confirmPassword -> errorMsg = "Passwords do not match."
                            else -> {
                                savePasswordHash(context, password)
                                onUnlocked()
                            }
                        }
                    } else {
                        if (verifyPassword(context, password)) {
                            onUnlocked()
                        } else {
                            errorMsg = "Incorrect password. Try again."
                            password = ""
                        }
                    }
                },
                colors = ButtonDefaults.buttonColors(containerColor = AuthCyan),
                shape = RoundedCornerShape(12.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(48.dp)
            ) {
                Text(
                    text = if (hasSavedPassword) "Unlock" else "Save & Continue",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color.White
                )
            }
        }
    }
}

private fun hasPasswordSet(context: Context): Boolean {
    val prefs = context.getSharedPreferences(AUTH_PREFS, Context.MODE_PRIVATE)
    return !prefs.getString(KEY_HASH, null).isNullOrEmpty() &&
            !prefs.getString(KEY_SALT, null).isNullOrEmpty()
}

private fun savePasswordHash(context: Context, password: String) {
    val salt = ByteArray(16).also { SecureRandom().nextBytes(it) }
    val saltHex = salt.joinToString("") { "%02x".format(it) }
    val hashHex = sha256Hex(saltHex + password)
    context.getSharedPreferences(AUTH_PREFS, Context.MODE_PRIVATE)
        .edit()
        .putString(KEY_SALT, saltHex)
        .putString(KEY_HASH, hashHex)
        .apply()
}

private fun verifyPassword(context: Context, password: String): Boolean {
    val prefs = context.getSharedPreferences(AUTH_PREFS, Context.MODE_PRIVATE)
    val saltHex = prefs.getString(KEY_SALT, null) ?: return false
    val savedHash = prefs.getString(KEY_HASH, null) ?: return false
    val candidate = sha256Hex(saltHex + password)
    return MessageDigest.isEqual(savedHash.toByteArray(), candidate.toByteArray())
}

private fun sha256Hex(input: String): String {
    val digest = MessageDigest.getInstance("SHA-256").digest(input.toByteArray(Charsets.UTF_8))
    return digest.joinToString("") { "%02x".format(it) }
}