package com.example.myapplication

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.Ringtone
import android.media.RingtoneManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.util.Patterns
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.Crossfade
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.myapplication.ui.theme.MyApplicationTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.text.SimpleDateFormat
import java.util.*
import android.content.pm.PackageManager

data class FallEvent(
    val id: String,
    val dateTime: Long,
    val place: String,
    val watchSource: Boolean,
    val memberName: String = "",
    val contactPhone: String = "",
    val weatherSummary: String = "",
    val nearestHospital: String = "",
    val hospitalLat: Double? = null,
    val hospitalLon: Double? = null,
    val active: Boolean = false
)

data class FriendContact(
    val id: String,
    val email: String,
    val name: String,
    val registered: Boolean
)

data class WatchedPerson(
    val userId: String,
    val name: String,
    val email: String,
    val emergencyActive: Boolean
)

data class FriendsOverview(
    val friends: List<FriendContact>,
    val watching: List<WatchedPerson>
)

data class AuthResult(
    val token: String,
    val userId: String,
    val name: String,
    val emergencyPhone: String,
    val familyId: String
)

data class FamilyHubState(
    val hallOccupied: Boolean,
    val bedroomOccupied: Boolean,
    val bathroomOccupied: Boolean,
    val weatherAlert: String?,
    val weatherCondition: String?,
    val weatherText: String?,
    val currentLocation: String?,
    val nearestHospital: String?,
    val hospitalLat: Double?,
    val hospitalLon: Double?,
    val emergencyActive: Boolean,
    val events: List<FallEvent>
)

private var currentAlertRingtone: Ringtone? = null
private const val DEFAULT_FAMILY_ID = "fam_01"
private const val FALL_CHANNEL_ID = "safehome_fall_alerts"

private val DEFAULT_BASE_URLS = listOf(
    "http://127.0.0.1:8000",
    "http://10.0.2.2:8000"
)

private class ApiHttpException(message: String) : Exception(message)

private object SafeHomeApi {

    @Volatile
    var customBaseUrl: String? = null

    @Volatile
    private var activeBaseUrl: String? = null

    private fun normalizeUrl(raw: String): String {
        val trimmed = raw.trim().trimEnd('/')
        if (trimmed.isEmpty()) return ""
        return if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) {
            trimmed
        } else {
            "https://$trimmed"
        }
    }

    private fun requestSingle(
        baseUrl: String,
        method: String,
        path: String,
        body: JSONObject? = null,
        token: String? = null
    ): JSONObject {
        val url = URL("$baseUrl$path")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 5000
            readTimeout = 10000
            setRequestProperty("Accept", "application/json")
            if (!token.isNullOrBlank()) {
                setRequestProperty("Authorization", "Bearer $token")
            }
            if (body != null) {
                setRequestProperty("Content-Type", "application/json; charset=UTF-8")
                doOutput = true
            }
        }

        try {
            if (body != null) {
                OutputStreamWriter(conn.outputStream, Charsets.UTF_8).use { writer ->
                    writer.write(body.toString())
                    writer.flush()
                }
            }

            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val raw = stream?.let {
                BufferedReader(InputStreamReader(it, Charsets.UTF_8)).use { br -> br.readText() }
            }.orEmpty()

            val json = if (raw.isNotBlank()) JSONObject(raw) else JSONObject()
            if (code !in 200..299) {
                val msg = json.optString("detail").ifBlank { "HTTP грешка $code" }
                throw ApiHttpException(msg)
            }
            return json
        } finally {
            conn.disconnect()
        }
    }

    private fun request(
        method: String,
        path: String,
        body: JSONObject? = null,
        token: String? = null
    ): JSONObject {
        val custom = customBaseUrl?.let { normalizeUrl(it) }?.takeIf { it.isNotBlank() }
        val urlsToTry = buildList {
            if (custom != null) add(custom)
            activeBaseUrl?.let { if (it !in this) add(it) }
            DEFAULT_BASE_URLS.forEach { if (it !in this) add(it) }
        }

        val errors = mutableListOf<String>()
        for (baseUrl in urlsToTry) {
            try {
                val res = requestSingle(baseUrl, method, path, body, token)
                activeBaseUrl = baseUrl
                return res
            } catch (httpErr: ApiHttpException) {
                activeBaseUrl = baseUrl
                throw httpErr
            } catch (netErr: Exception) {
                if (activeBaseUrl == baseUrl) activeBaseUrl = null
                errors.add("$baseUrl -> ${netErr.javaClass.simpleName}: ${netErr.localizedMessage}")
            }
        }
        throw Exception("Няма връзка със сървъра:\n" + errors.joinToString("\n"))
    }

    suspend fun login(email: String, password: String): AuthResult = withContext(Dispatchers.IO) {
        val payload = JSONObject().apply {
            put("email", email)
            put("password", password)
        }
        val res = request("POST", "/auth/login", payload)
        AuthResult(
            token = res.getString("token"),
            userId = res.getString("user_id"),
            name = res.getString("name"),
            emergencyPhone = res.optString("emergency_phone", ""),
            familyId = res.optString("family_id", DEFAULT_FAMILY_ID)
        )
    }

    suspend fun register(
        name: String,
        email: String,
        password: String,
        familyMembers: String,
        phone: String,
        lat: Double,
        lon: Double
    ): AuthResult = withContext(Dispatchers.IO) {
        val payload = JSONObject().apply {
            put("name", name)
            put("email", email)
            put("password", password)
            put("family_members", familyMembers)
            put("emergency_phone", phone)
            put("lat", lat)
            put("lon", lon)
        }
        val res = request("POST", "/auth/register", payload)
        AuthResult(
            token = res.getString("token"),
            userId = res.getString("user_id"),
            name = res.getString("name"),
            emergencyPhone = res.optString("emergency_phone", phone),
            familyId = res.optString("family_id", DEFAULT_FAMILY_ID)
        )
    }

    suspend fun logout(token: String) = withContext(Dispatchers.IO) {
        try {
            request("POST", "/auth/logout", JSONObject(), token)
        } catch (_: Exception) {
        }
    }

    suspend fun getFriends(token: String): FriendsOverview = withContext(Dispatchers.IO) {
        val res = request("GET", "/friends", token = token)
        val friendsArr = res.optJSONArray("friends")
        val friends = mutableListOf<FriendContact>()
        if (friendsArr != null) {
            for (i in 0 until friendsArr.length()) {
                val o = friendsArr.getJSONObject(i)
                friends.add(
                    FriendContact(
                        id = o.getString("id"),
                        email = o.getString("email"),
                        name = o.optString("name", o.getString("email")),
                        registered = o.optBoolean("registered", false)
                    )
                )
            }
        }
        val watchingArr = res.optJSONArray("watching")
        val watching = mutableListOf<WatchedPerson>()
        if (watchingArr != null) {
            for (i in 0 until watchingArr.length()) {
                val o = watchingArr.getJSONObject(i)
                watching.add(
                    WatchedPerson(
                        userId = o.getString("user_id"),
                        name = o.getString("name"),
                        email = o.getString("email"),
                        emergencyActive = o.optBoolean("emergency_active", false)
                    )
                )
            }
        }
        FriendsOverview(friends, watching)
    }

    suspend fun addFriend(token: String, email: String) = withContext(Dispatchers.IO) {
        val payload = JSONObject().apply { put("email", email) }
        request("POST", "/friends", payload, token)
    }

    suspend fun removeFriend(token: String, linkId: String) = withContext(Dispatchers.IO) {
        request("DELETE", "/friends/$linkId", token = token)
    }

    suspend fun getFamilyState(token: String, familyId: String): FamilyHubState =
        withContext(Dispatchers.IO) {
            val res = request("GET", "/families/$familyId/state", token = token)
            val eventsArray = res.optJSONArray("events")
            val events = mutableListOf<FallEvent>()
            if (eventsArray != null) {
                for (i in 0 until eventsArray.length()) {
                    val obj = eventsArray.getJSONObject(i)
                    events.add(
                        FallEvent(
                            id = obj.getString("id"),
                            dateTime = obj.getLong("date_time"),
                            place = obj.getString("place"),
                            watchSource = obj.optBoolean("watch_source", false),
                            memberName = obj.optString("member_name", "").let { if (it == "null") "" else it },
                            contactPhone = obj.optString("contact_phone", "").let { if (it == "null") "" else it },
                            weatherSummary = obj.optString("weather_summary", "").let { if (it == "null") "" else it },
                            nearestHospital = obj.optString("nearest_hospital", "").let { if (it == "null") "" else it },
                            hospitalLat = if (obj.has("hospital_lat") && !obj.isNull("hospital_lat")) obj.getDouble("hospital_lat") else null,
                            hospitalLon = if (obj.has("hospital_lon") && !obj.isNull("hospital_lon")) obj.getDouble("hospital_lon") else null,
                            active = obj.optBoolean("active", false)
                        )
                    )
                }
            }
            FamilyHubState(
                hallOccupied = res.optBoolean("hall_occupied", false),
                bedroomOccupied = res.optBoolean("bedroom_occupied", false),
                bathroomOccupied = res.optBoolean("bathroom_occupied", false),
                weatherAlert = res.optString("weather_alert").takeIf { it.isNotBlank() && it != "null" },
                weatherCondition = res.optString("weather_condition").takeIf { it.isNotBlank() && it != "null" },
                weatherText = res.optString("weather_text").takeIf { it.isNotBlank() && it != "null" },
                currentLocation = res.optString("current_location").takeIf { it.isNotBlank() && it != "null" },
                nearestHospital = res.optString("nearest_hospital").takeIf { it.isNotBlank() && it != "null" },
                hospitalLat = if (res.has("hospital_lat") && !res.isNull("hospital_lat")) res.getDouble("hospital_lat") else null,
                hospitalLon = if (res.has("hospital_lon") && !res.isNull("hospital_lon")) res.getDouble("hospital_lon") else null,
                emergencyActive = res.optBoolean("emergency_active", false),
                events = events
            )
        }

    suspend fun updateEnvironment(
        token: String,
        familyId: String,
        location: String,
        weatherCondition: String?,
        weatherText: String?,
        lat: Double?,
        lon: Double?
    ): JSONObject = withContext(Dispatchers.IO) {
        val payload = JSONObject().apply {
            put("current_location", location)
            if (weatherCondition != null) put("weather_condition", weatherCondition)
            if (weatherText != null) put("weather_text", weatherText)
            if (lat != null) put("lat", lat)
            if (lon != null) put("lon", lon)
        }
        request("POST", "/families/$familyId/environment", payload, token)
    }

    suspend fun updateMemberLocation(
        token: String,
        familyId: String,
        memberId: String,
        memberName: String,
        atHome: Boolean,
        lat: Double,
        lon: Double
    ) = withContext(Dispatchers.IO) {
        val payload = JSONObject().apply {
            put("member_id", memberId)
            put("member_name", memberName)
            put("at_home", atHome)
            put("lat", lat)
            put("lon", lon)
        }
        request("POST", "/families/$familyId/member-location", payload, token)
    }

    suspend fun pushFallEvent(
        token: String,
        familyId: String,
        roomCode: String,
        place: String,
        memberName: String,
        reason: String,
        watchSource: Boolean,
        lat: Double?,
        lon: Double?
    ): JSONObject = withContext(Dispatchers.IO) {
        val payload = JSONObject().apply {
            put("room_code", roomCode)
            put("place", place)
            put("member_name", memberName)
            put("reason", reason)
            put("watch_source", watchSource)
            if (lat != null) put("lat", lat)
            if (lon != null) put("lon", lon)
        }
        request("POST", "/families/$familyId/events", payload, token)
    }

    suspend fun acknowledgeEmergency(
        token: String,
        familyId: String,
        memberId: String
    ) = withContext(Dispatchers.IO) {
        val payload = JSONObject().apply {
            put("member_id", memberId)
        }
        request("POST", "/families/$familyId/acknowledge", payload, token)
    }
}

private object C {
    val Bg = Color(0xFFF6F5F2)
    val Surface = Color(0xFFFFFFFF)
    val Sunken = Color(0xFFEDEBE6)
    val Ink = Color(0xFF1F1E1B)
    val Ink2 = Color(0xFF5E5B54)
    val Ink3 = Color(0xFF77736B)
    val Line = Color(0x141F1E1B)
    val LineStrong = Color(0x291F1E1B)
    val Pine = Color(0xFF2F6B4F)
    val PineSoft = Color(0xFFE6EFE9)
    val Alert = Color(0xFFA93226)
    val Amber = Color(0xFFB7791F)
}

private object T {
    val Display = TextStyle(fontSize = 28.sp, lineHeight = 34.sp, fontWeight = FontWeight.SemiBold)
    val Title = TextStyle(fontSize = 20.sp, lineHeight = 26.sp, fontWeight = FontWeight.SemiBold)
    val Body = TextStyle(fontSize = 16.sp, lineHeight = 22.sp, fontWeight = FontWeight.Normal)
    val Label = TextStyle(fontSize = 14.sp, lineHeight = 20.sp, fontWeight = FontWeight.Medium)
    val Meta = TextStyle(fontSize = 12.sp, lineHeight = 16.sp, fontWeight = FontWeight.Normal)
    val Time = Label.copy(fontFeatureSettings = "tnum")
}

private fun Modifier.panel(radius: Dp = 16.dp): Modifier {
    val shape = RoundedCornerShape(radius)
    return this
        .clip(shape)
        .background(C.Surface)
        .border(1.dp, C.Line, shape)
}

@Composable
private fun flatElevation() = ButtonDefaults.buttonElevation(
    defaultElevation = 0.dp,
    pressedElevation = 0.dp,
    focusedElevation = 0.dp,
    hoveredElevation = 0.dp
)

@Composable
private fun StatusDot(color: Color, size: Dp = 8.dp) {
    Box(
        modifier = Modifier
            .size(size)
            .clip(CircleShape)
            .background(color)
    )
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            MyApplicationTheme {
                SafeHomeApp()
            }
        }
    }
}

@Composable
fun SafeHomeApp() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val prefs = remember {
        context.getSharedPreferences("safehome_session", Context.MODE_PRIVATE)
    }

    var serverUrl by remember {
        val saved = prefs.getString("server_url", "") ?: ""
        SafeHomeApi.customBaseUrl = saved.ifBlank { null }
        mutableStateOf(saved)
    }
    var authToken by remember { mutableStateOf(prefs.getString("auth_token", "") ?: "") }
    var userId by remember { mutableStateOf(prefs.getString("user_id", "") ?: "") }
    var familyId by remember { mutableStateOf(prefs.getString("family_id", DEFAULT_FAMILY_ID) ?: DEFAULT_FAMILY_ID) }
    var isLoggedIn by remember {
        mutableStateOf(prefs.getBoolean("is_logged_in", false) && authToken.isNotBlank())
    }
    var personName by remember { mutableStateOf(prefs.getString("person_name", "") ?: "") }
    var emergencyPhone by remember { mutableStateOf(prefs.getString("emergency_phone", "") ?: "") }

    if (!isLoggedIn) {
        AuthScreen(
            serverUrl = serverUrl,
            onServerUrlChange = { newUrl ->
                serverUrl = newUrl
                SafeHomeApi.customBaseUrl = newUrl.trim().ifBlank { null }
                prefs.edit().putString("server_url", newUrl.trim()).apply()
            },
            onAuthSuccess = { auth ->
                prefs.edit()
                    .putBoolean("is_logged_in", true)
                    .putString("auth_token", auth.token)
                    .putString("user_id", auth.userId)
                    .putString("person_name", auth.name)
                    .putString("emergency_phone", auth.emergencyPhone)
                    .putString("family_id", auth.familyId)
                    .apply()
                authToken = auth.token
                userId = auth.userId
                personName = auth.name
                emergencyPhone = auth.emergencyPhone
                familyId = auth.familyId
                isLoggedIn = true
            }
        )
    } else {
        HomeSafetyScreen(
            authToken = authToken,
            userId = userId,
            familyId = familyId,
            personName = personName,
            emergencyPhone = emergencyPhone,
            onLogout = {
                val oldToken = authToken
                stopAlertAndVibrate(context)
                scope.launch { SafeHomeApi.logout(oldToken) }
                prefs.edit()
                    .remove("is_logged_in")
                    .remove("auth_token")
                    .remove("user_id")
                    .remove("person_name")
                    .remove("emergency_phone")
                    .remove("family_id")
                    .apply()
                authToken = ""
                userId = ""
                personName = ""
                emergencyPhone = ""
                familyId = DEFAULT_FAMILY_ID
                isLoggedIn = false
            }
        )
    }
}

@Composable
fun AuthScreen(
    serverUrl: String,
    onServerUrlChange: (String) -> Unit,
    onAuthSuccess: (AuthResult) -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    var isLoginMode by remember { mutableStateOf(true) }
    var isCheckingLogin by remember { mutableStateOf(false) }
    var showServerField by remember { mutableStateOf(serverUrl.isNotBlank()) }

    var name by remember { mutableStateOf("") }
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var familyMembers by remember { mutableStateOf("") }
    var phone by remember { mutableStateOf("") }

    var nameError by remember { mutableStateOf<String?>(null) }
    var emailError by remember { mutableStateOf<String?>(null) }
    var passwordError by remember { mutableStateOf<String?>(null) }
    var familyError by remember { mutableStateOf<String?>(null) }
    var phoneError by remember { mutableStateOf<String?>(null) }

    fun clearErrors() {
        nameError = null; emailError = null; passwordError = null; familyError = null; phoneError = null
    }

    fun handleLogin() {
        val cleanEmail = email.trim().lowercase()
        val cleanPassword = password

        emailError = when {
            cleanEmail.isEmpty() -> "Моля, въведете имейл адрес"
            !Patterns.EMAIL_ADDRESS.matcher(cleanEmail).matches() -> "Невалиден имейл адрес"
            else -> null
        }
        passwordError = if (cleanPassword.isEmpty()) "Моля, въведете парола" else null
        if (emailError != null || passwordError != null) return

        isCheckingLogin = true
        scope.launch {
            try {
                val auth = SafeHomeApi.login(cleanEmail, cleanPassword)
                isCheckingLogin = false
                Toast.makeText(context, "Успешен вход!", Toast.LENGTH_SHORT).show()
                onAuthSuccess(auth)
            } catch (err: Exception) {
                isCheckingLogin = false
                passwordError = err.localizedMessage ?: "Грешен имейл или парола"
            }
        }
    }

    fun handleRegister() {
        val cleanName = name.trim()
        val cleanEmail = email.trim().lowercase()
        val cleanPassword = password
        val cleanFamily = familyMembers.trim()
        val cleanPhone = phone.trim()

        nameError = when {
            cleanName.isEmpty() -> "Моля, въведете име и фамилия"
            cleanName.length < 2 -> "Името трябва да е поне 2 символа"
            else -> null
        }
        emailError = when {
            cleanEmail.isEmpty() -> "Моля, въведете имейл адрес"
            !Patterns.EMAIL_ADDRESS.matcher(cleanEmail).matches() -> "Невалиден имейл адрес"
            else -> null
        }
        passwordError = when {
            cleanPassword.isEmpty() -> "Моля, въведете парола"
            cleanPassword.length < 6 -> "Паролата трябва да е поне 6 символа"
            else -> null
        }
        familyError = if (cleanFamily.isEmpty()) "Въведете поне един близък човек" else null
        phoneError = when {
            cleanPhone.isEmpty() -> "Моля, въведете спешен телефон"
            cleanPhone.count { it.isDigit() } < 8 -> "Телефонът трябва да съдържа поне 8 цифри"
            else -> null
        }
        if (nameError != null || emailError != null || passwordError != null || familyError != null || phoneError != null) return

        isCheckingLogin = true
        scope.launch {
            try {
                val coords = try {
                    getDeviceCoordinates(context)
                } catch (_: Exception) {
                    Pair(42.6977, 23.3219)
                }
                val auth = SafeHomeApi.register(
                    name = cleanName,
                    email = cleanEmail,
                    password = cleanPassword,
                    familyMembers = cleanFamily,
                    phone = cleanPhone,
                    lat = coords.first,
                    lon = coords.second
                )
                isCheckingLogin = false
                Toast.makeText(context, "Акаунтът е създаден!", Toast.LENGTH_SHORT).show()
                onAuthSuccess(auth)
            } catch (err: Exception) {
                isCheckingLogin = false
                emailError = err.localizedMessage ?: "Грешка при регистрация"
            }
        }
    }

    Scaffold(containerColor = C.Bg) { innerPadding ->
        Column(
            modifier = Modifier
                .padding(innerPadding)
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 24.dp, vertical = 28.dp),
            verticalArrangement = Arrangement.Center
        ) {
            Text("SafeHome", style = T.Display, color = C.Ink)
            Spacer(modifier = Modifier.height(4.dp))
            Text("Сигурност и грижа у дома", style = T.Label, color = C.Ink2)
            Spacer(modifier = Modifier.height(24.dp))
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(12.dp))
                    .background(C.Sunken)
                    .padding(4.dp)
            ) {
                Button(
                    onClick = { isLoginMode = true; clearErrors() },
                    shape = RoundedCornerShape(8.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = if (isLoginMode) C.Surface else Color.Transparent,
                        contentColor = if (isLoginMode) C.Ink else C.Ink2
                    ),
                    elevation = flatElevation(),
                    modifier = Modifier.weight(1f)
                ) { Text("Вход", style = T.Label) }
                Button(
                    onClick = { isLoginMode = false; clearErrors() },
                    shape = RoundedCornerShape(8.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = if (!isLoginMode) C.Surface else Color.Transparent,
                        contentColor = if (!isLoginMode) C.Ink else C.Ink2
                    ),
                    elevation = flatElevation(),
                    modifier = Modifier.weight(1f)
                ) { Text("Регистрация", style = T.Label) }
            }
            Spacer(modifier = Modifier.height(16.dp))
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .panel()
                    .padding(20.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                if (!isLoginMode) {
                    CleanTextField(
                        value = name,
                        onValueChange = { name = it; if (nameError != null) nameError = null },
                        label = "Име и фамилия",
                        errorMessage = nameError
                    )
                }
                CleanTextField(
                    value = email,
                    onValueChange = { email = it; if (emailError != null) emailError = null },
                    label = "Имейл адрес",
                    keyboardType = KeyboardType.Email,
                    errorMessage = emailError
                )
                CleanTextField(
                    value = password,
                    onValueChange = { password = it; if (passwordError != null) passwordError = null },
                    label = if (isLoginMode) "Парола" else "Парола (поне 6 символа)",
                    isPassword = true,
                    errorMessage = passwordError
                )
                if (!isLoginMode) {
                    HorizontalDivider(color = C.Line, modifier = Modifier.padding(vertical = 4.dp))
                    CleanTextField(
                        value = familyMembers,
                        onValueChange = { familyMembers = it; if (familyError != null) familyError = null },
                        label = "Близки (имейли или имена)",
                        errorMessage = familyError
                    )
                    CleanTextField(
                        value = phone,
                        onValueChange = { input ->
                            phone = input.filter { it.isDigit() || it == '+' || it == ' ' }
                            if (phoneError != null) phoneError = null
                        },
                        label = "Телефон за спешни известия",
                        keyboardType = KeyboardType.Phone,
                        errorMessage = phoneError
                    )
                }
                if (showServerField) {
                    HorizontalDivider(color = C.Line, modifier = Modifier.padding(vertical = 4.dp))
                    CleanTextField(
                        value = serverUrl,
                        onValueChange = onServerUrlChange,
                        label = "Сървър URL (напр. https://...ts.net)",
                        keyboardType = KeyboardType.Uri
                    )
                }
            }
            Spacer(modifier = Modifier.height(20.dp))
            Button(
                onClick = { if (!isCheckingLogin) { if (isLoginMode) handleLogin() else handleRegister() } },
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(containerColor = C.Pine, contentColor = Color.White),
                elevation = flatElevation(),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(52.dp)
            ) {
                if (isCheckingLogin) {
                    CircularProgressIndicator(color = Color.White, modifier = Modifier.size(20.dp), strokeWidth = 2.dp)
                } else {
                    Text(
                        text = if (isLoginMode) "Влез в акаунта" else "Създай акаунт",
                        style = T.Body,
                        fontWeight = FontWeight.SemiBold
                    )
                }
            }
            Spacer(modifier = Modifier.height(8.dp))
            TextButton(
                onClick = { isLoginMode = !isLoginMode; clearErrors() },
                modifier = Modifier.align(Alignment.CenterHorizontally)
            ) {
                Text(
                    text = if (isLoginMode) "Нямате акаунт? Създайте нов" else "Вече имате акаунт? Влезте тук",
                    style = T.Label,
                    color = C.Pine
                )
            }
            TextButton(
                onClick = { showServerField = !showServerField },
                modifier = Modifier.align(Alignment.CenterHorizontally)
            ) {
                Text(
                    text = if (showServerField) "Скрий настройки на сървъра" else "Настройка на сървър (Tailscale / IP)",
                    style = T.Meta,
                    color = C.Ink3
                )
            }
        }
    }
}

@Composable
fun CleanTextField(
    value: String,
    onValueChange: (String) -> Unit,
    label: String,
    keyboardType: KeyboardType = KeyboardType.Text,
    isPassword: Boolean = false,
    errorMessage: String? = null
) {
    Column(modifier = Modifier.fillMaxWidth()) {
        OutlinedTextField(
            value = value,
            onValueChange = onValueChange,
            label = { Text(label, style = T.Label) },
            isError = errorMessage != null,
            shape = RoundedCornerShape(12.dp),
            singleLine = true,
            visualTransformation = if (isPassword) PasswordVisualTransformation() else VisualTransformation.None,
            keyboardOptions = KeyboardOptions(keyboardType = keyboardType),
            colors = OutlinedTextFieldDefaults.colors(
                focusedTextColor = C.Ink,
                unfocusedTextColor = C.Ink,
                errorTextColor = C.Ink,
                focusedBorderColor = C.Pine,
                unfocusedBorderColor = C.LineStrong,
                focusedLabelColor = C.Pine,
                unfocusedLabelColor = C.Ink3,
                errorBorderColor = C.Alert,
                errorLabelColor = C.Alert,
                cursorColor = C.Pine
            ),
            modifier = Modifier.fillMaxWidth()
        )
        if (errorMessage != null) {
            Text(
                text = errorMessage,
                style = T.Meta,
                color = C.Alert,
                modifier = Modifier.padding(start = 4.dp, top = 4.dp)
            )
        }
    }
}

@Composable
fun HomeSafetyScreen(
    authToken: String,
    userId: String,
    familyId: String,
    personName: String,
    emergencyPhone: String,
    onLogout: () -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var tabIndex by remember { mutableIntStateOf(0) }
    var menuOpen by remember { mutableStateOf(false) }
    var fromWatch by remember { mutableStateOf(false) }
    var fallDangerActive by remember { mutableStateOf(false) }
    var vibrating by remember { mutableStateOf(false) }
    var weatherCondition by remember { mutableStateOf("normal") }
    var weatherText by remember { mutableStateOf("Зареждане на времето...") }
    var currentLocation by remember { mutableStateOf("Определяне на локация...") }
    var nearestHospital by remember { mutableStateOf("") }
    var isRefreshingEnv by remember { mutableStateOf(false) }
    var hallActive by remember { mutableStateOf(true) }
    var bedroomActive by remember { mutableStateOf(false) }
    var bathActive by remember { mutableStateOf(false) }
    val history = remember { mutableStateListOf<FallEvent>() }
    var lastNotifiedEventId by remember { mutableStateOf<String?>(null) }

    var friendsOverview by remember { mutableStateOf(FriendsOverview(emptyList(), emptyList())) }
    var newFriendEmail by remember { mutableStateOf("") }
    var friendError by remember { mutableStateOf<String?>(null) }
    var isAddingFriend by remember { mutableStateOf(false) }

    fun reloadFriends() {
        scope.launch {
            try {
                friendsOverview = SafeHomeApi.getFriends(authToken)
            } catch (_: Exception) {
            }
        }
    }

    LaunchedEffect(authToken, familyId) {
        reloadFriends()
        while (isActive) {
            try {
                val newState = SafeHomeApi.getFamilyState(authToken, familyId)
                hallActive = newState.hallOccupied
                bedroomActive = newState.bedroomOccupied
                bathActive = newState.bathroomOccupied

                if (!newState.weatherAlert.isNullOrBlank()) {
                    weatherCondition = "ice"
                    weatherText = newState.weatherAlert
                } else if (!newState.weatherText.isNullOrBlank()) {
                    weatherCondition = newState.weatherCondition ?: "normal"
                    weatherText = newState.weatherText
                }

                if (!newState.currentLocation.isNullOrBlank() &&
                    (currentLocation == "Определяне на локация..." || currentLocation == "Неуспешна локация")
                ) {
                    currentLocation = newState.currentLocation
                }
                if (!newState.nearestHospital.isNullOrBlank()) {
                    nearestHospital = newState.nearestHospital
                }

                val activeEvent = newState.events.firstOrNull { it.active }
                if (newState.emergencyActive && !fallDangerActive) {
                    fallDangerActive = true
                    vibrating = true
                    if (activeEvent != null && activeEvent.id != lastNotifiedEventId) {
                        lastNotifiedEventId = activeEvent.id
                        showFallNotification(context, activeEvent)
                    }
                } else if (newState.emergencyActive && activeEvent != null && activeEvent.id != lastNotifiedEventId) {
                    lastNotifiedEventId = activeEvent.id
                    showFallNotification(context, activeEvent)
                } else if (!newState.emergencyActive && fallDangerActive) {
                    fallDangerActive = false
                    vibrating = false
                    stopAlertAndVibrate(context)
                }

                history.clear()
                history.addAll(newState.events)
            } catch (_: Exception) {
            }
            delay(2500L)
        }
    }

    LaunchedEffect(tabIndex) {
        if (tabIndex == 1) reloadFriends()
    }

    fun refreshLocationAndWeather() {
        scope.launch {
            isRefreshingEnv = true
            var coords: Pair<Double, Double>? = null
            var locText = currentLocation
            var wCond: String? = null
            var wDesc: String? = null

            try {
                coords = getDeviceCoordinates(context)
                locText = fetchAddressFromCoordinates(context, coords.first, coords.second)
                currentLocation = locText
            } catch (_: Exception) {
            }

            try {
                val c = coords ?: Pair(42.6977, 23.3219)
                val weather = fetchLiveWeather(c.first, c.second)
                wCond = weather.condition
                wDesc = weather.description
                weatherCondition = weather.condition
                weatherText = weather.description
            } catch (_: Exception) {
            }

            try {
                val res = SafeHomeApi.updateEnvironment(
                    token = authToken,
                    familyId = familyId,
                    location = locText,
                    weatherCondition = wCond,
                    weatherText = wDesc,
                    lat = coords?.first,
                    lon = coords?.second
                )
                val serverWeather = res.optString("weather_text")
                if (serverWeather.isNotBlank() && serverWeather != "null") {
                    weatherCondition = res.optString("weather_condition", "normal")
                    weatherText = serverWeather
                }
                val serverHosp = res.optString("nearest_hospital")
                if (serverHosp.isNotBlank() && serverHosp != "null") {
                    nearestHospital = serverHosp
                }
            } catch (_: Exception) {
            }
            isRefreshingEnv = false
        }
    }

    val permissionsLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestMultiplePermissions()
    ) { refreshLocationAndWeather() }

    LaunchedEffect(Unit) {
        val perms = mutableListOf(
            Manifest.permission.ACCESS_FINE_LOCATION,
            Manifest.permission.ACCESS_COARSE_LOCATION
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            perms.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        permissionsLauncher.launch(perms.toTypedArray())
    }

    LaunchedEffect(vibrating) {
        if (vibrating) {
            while (vibrating) {
                playAlertAndVibrate(context)
                delay(850L)
            }
        } else {
            stopAlertAndVibrate(context)
        }
    }

    fun onWatchModeChanged(watchSelected: Boolean) {
        fromWatch = watchSelected
        if (watchSelected) {
            hallActive = false; bedroomActive = false; bathActive = false
            refreshLocationAndWeather()
        } else if (!hallActive && !bedroomActive && !bathActive) {
            hallActive = true
        }
        scope.launch {
            try {
                val coords = try {
                    getDeviceCoordinates(context)
                } catch (_: Exception) {
                    Pair(42.6977, 23.3219)
                }
                SafeHomeApi.updateMemberLocation(
                    token = authToken,
                    familyId = familyId,
                    memberId = userId.ifBlank { "user_1" },
                    memberName = personName,
                    atHome = !watchSelected,
                    lat = coords.first,
                    lon = coords.second
                )
            } catch (_: Exception) {
            }
        }
    }

    fun stopVibration() {
        vibrating = false
        stopAlertAndVibrate(context)
    }

    fun receiveFallSignal() {
        val roomCode = when {
            fromWatch -> "OUTSIDE"
            bedroomActive -> "BEDROOM"
            bathActive -> "BATHROOM"
            else -> "HALL"
        }
        val place = if (fromWatch) currentLocation else when (roomCode) {
            "BEDROOM" -> "Спалня"
            "BATHROOM" -> "Баня"
            else -> "Хол"
        }
        fallDangerActive = true
        vibrating = true
        val localEvent = FallEvent(
            id = System.currentTimeMillis().toString(),
            dateTime = System.currentTimeMillis(),
            place = place,
            watchSource = fromWatch,
            memberName = personName,
            contactPhone = emergencyPhone,
            weatherSummary = weatherText,
            nearestHospital = nearestHospital,
            active = true
        )
        history.add(0, localEvent)

        scope.launch {
            try {
                val coords = if (fromWatch) {
                    try { getDeviceCoordinates(context) } catch (_: Exception) { null }
                } else {
                    null
                }
                val res = SafeHomeApi.pushFallEvent(
                    token = authToken,
                    familyId = familyId,
                    roomCode = roomCode,
                    place = place,
                    memberName = personName,
                    reason = "SIMULATED FALL",
                    watchSource = fromWatch,
                    lat = coords?.first,
                    lon = coords?.second
                )
                val serverWeather = res.optString("weather_summary")
                val serverHospital = res.optString("nearest_hospital")
                if (history.isNotEmpty() && history[0].id == localEvent.id) {
                    history[0] = history[0].copy(
                        weatherSummary = serverWeather.ifBlank { history[0].weatherSummary },
                        nearestHospital = serverHospital.ifBlank { history[0].nearestHospital }
                    )
                }
            } catch (e: Exception) {
                Toast.makeText(context, "Грешка при запис: ${e.localizedMessage}", Toast.LENGTH_SHORT).show()
            }
        }
    }

    fun acknowledgeFall(danger: Boolean) {
        fallDangerActive = danger
        if (!danger) {
            vibrating = false
            stopAlertAndVibrate(context)
            scope.launch {
                try {
                    SafeHomeApi.acknowledgeEmergency(
                        token = authToken,
                        familyId = familyId,
                        memberId = userId.ifBlank { "user_1" }
                    )
                } catch (_: Exception) {
                }
            }
        }
    }

    fun dialPhone(number: String) {
        try {
            val target = number.ifBlank { emergencyPhone }
            context.startActivity(Intent(Intent.ACTION_DIAL, Uri.parse("tel:$target")))
        } catch (_: Exception) {
        }
    }

    fun openHospitalInMaps(hospitalName: String, lat: Double?, lon: Double?) {
        try {
            val uri = if (lat != null && lon != null) {
                Uri.parse("geo:$lat,$lon?q=$lat,$lon(${Uri.encode(hospitalName)})")
            } else {
                val cleanName = hospitalName.substringBefore("(").trim().ifBlank { "hospital" }
                Uri.parse("geo:0,0?q=${Uri.encode(cleanName)}")
            }
            context.startActivity(Intent(Intent.ACTION_VIEW, uri))
        } catch (_: Exception) {
        }
    }

    Scaffold(
        containerColor = C.Bg,
        topBar = {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(C.Bg)
                    .windowInsetsPadding(WindowInsets.statusBars)
                    .padding(start = 20.dp, end = 8.dp, top = 8.dp, bottom = 8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    val title = when (tabIndex) {
                        0 -> "Начало"
                        1 -> "Близки"
                        else -> "История"
                    }
                    Text(title, style = T.Title, color = C.Ink)
                    Text(personName, style = T.Meta, color = C.Ink3)
                }
                Box {
                    IconButton(onClick = { menuOpen = true }) {
                        Icon(Icons.Default.MoreVert, contentDescription = "Меню", tint = C.Ink2, modifier = Modifier.size(20.dp))
                    }
                    DropdownMenu(
                        expanded = menuOpen,
                        onDismissRequest = { menuOpen = false },
                        containerColor = C.Surface
                    ) {
                        DropdownMenuItem(
                            text = { Text("Тест на тревога", style = T.Body, color = C.Ink) },
                            onClick = { menuOpen = false; receiveFallSignal() }
                        )
                        DropdownMenuItem(
                            text = { Text("Изход", style = T.Body, color = C.Ink) },
                            onClick = { menuOpen = false; onLogout() }
                        )
                    }
                }
            }
        },
        bottomBar = {
            Column {
                HorizontalDivider(color = C.Line)
                NavigationBar(containerColor = C.Surface, tonalElevation = 0.dp) {
                    val itemColors = NavigationBarItemDefaults.colors(
                        selectedIconColor = C.Pine,
                        selectedTextColor = C.Pine,
                        indicatorColor = C.PineSoft,
                        unselectedIconColor = C.Ink3,
                        unselectedTextColor = C.Ink3
                    )
                    NavigationBarItem(
                        selected = tabIndex == 0,
                        onClick = { tabIndex = 0 },
                        icon = { Icon(Icons.Default.Home, contentDescription = null) },
                        label = { Text("Начало", style = T.Meta) },
                        colors = itemColors
                    )
                    NavigationBarItem(
                        selected = tabIndex == 1,
                        onClick = { tabIndex = 1 },
                        icon = { Icon(Icons.Default.Person, contentDescription = null) },
                        label = { Text("Близки", style = T.Meta) },
                        colors = itemColors
                    )
                    NavigationBarItem(
                        selected = tabIndex == 2,
                        onClick = { tabIndex = 2 },
                        icon = { Icon(Icons.Default.DateRange, contentDescription = null) },
                        label = { Text("История", style = T.Meta) },
                        colors = itemColors
                    )
                }
            }
        }
    ) { innerPadding ->
        when (tabIndex) {
            0 -> {
                Column(
                    modifier = Modifier
                        .padding(innerPadding)
                        .fillMaxSize()
                        .verticalScroll(rememberScrollState())
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp)
                ) {
                    Crossfade(targetState = fallDangerActive, animationSpec = tween(200), label = "Status") { danger ->
                        if (danger) {
                            val activeOrLast = history.firstOrNull { it.active } ?: history.firstOrNull()
                            val displayWeather = activeOrLast?.weatherSummary?.takeIf { it.isNotBlank() } ?: weatherText
                            val displayHospital = activeOrLast?.nearestHospital?.takeIf { it.isNotBlank() } ?: nearestHospital
                            val targetPhone = activeOrLast?.contactPhone?.takeIf { it.isNotBlank() } ?: emergencyPhone
                            AlertPanel(
                                memberName = activeOrLast?.memberName ?: "",
                                place = activeOrLast?.place ?: "",
                                time = activeOrLast?.let { SimpleDateFormat("HH:mm", Locale.getDefault()).format(Date(it.dateTime)) } ?: "",
                                source = if (activeOrLast?.watchSource == true) "Смарт часовник" else "Домашни сензори",
                                weatherSummary = displayWeather,
                                nearestHospital = displayHospital,
                                emergencyPhone = targetPhone,
                                vibrating = vibrating,
                                onCall = { dialPhone(targetPhone) },
                                onOpenHospital = if (displayHospital.isNotBlank()) {
                                    { openHospitalInMaps(displayHospital, activeOrLast?.hospitalLat, activeOrLast?.hospitalLon) }
                                } else null,
                                onStopSound = { stopVibration() },
                                onCancel = { acknowledgeFall(false) }
                            )
                        } else {
                            StatusPanel(
                                fromWatch = fromWatch,
                                hall = hallActive,
                                bedroom = bedroomActive,
                                bath = bathActive,
                                location = if (isRefreshingEnv) "Обновяване на адреса..." else currentLocation
                            )
                        }
                    }
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .panel()
                            .padding(horizontal = 16.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("Режим на проследяване", style = T.Meta, color = C.Ink3)
                            Text(
                                if (fromWatch) "Смарт часовник" else "Домашни сензори",
                                style = T.Label,
                                color = C.Ink
                            )
                        }
                        Switch(
                            checked = fromWatch,
                            onCheckedChange = { onWatchModeChanged(it) },
                            colors = SwitchDefaults.colors(
                                checkedThumbColor = Color.White,
                                checkedTrackColor = C.Pine,
                                checkedBorderColor = C.Pine,
                                uncheckedThumbColor = Color.White,
                                uncheckedTrackColor = C.Sunken,
                                uncheckedBorderColor = C.LineStrong
                            )
                        )
                    }
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .panel()
                            .padding(start = 16.dp, end = 4.dp, top = 8.dp, bottom = 8.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                if (weatherCondition != "normal") {
                                    StatusDot(C.Amber, 6.dp)
                                    Spacer(modifier = Modifier.width(6.dp))
                                }
                                Text("Времето навън", style = T.Meta, color = C.Ink3)
                            }
                            Text(weatherText, style = T.Label, color = C.Ink)
                            if (nearestHospital.isNotBlank()) {
                                Spacer(modifier = Modifier.height(4.dp))
                                Text("Най-близка болница: $nearestHospital", style = T.Meta, color = C.Ink2)
                            }
                        }
                        IconButton(onClick = { refreshLocationAndWeather() }) {
                            Icon(Icons.Default.Refresh, contentDescription = "Обнови", tint = C.Ink2, modifier = Modifier.size(20.dp))
                        }
                    }
                }
            }
            1 -> {
                Column(
                    modifier = Modifier
                        .padding(innerPadding)
                        .fillMaxSize()
                        .verticalScroll(rememberScrollState())
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp)
                ) {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .panel()
                            .padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp)
                    ) {
                        Text("Добави близък по имейл", style = T.Label, color = C.Ink)
                        Text(
                            "Добавените тук хора ще получават аларма и известие на телефона си, ако паднеш.",
                            style = T.Meta,
                            color = C.Ink3
                        )
                        CleanTextField(
                            value = newFriendEmail,
                            onValueChange = { newFriendEmail = it; if (friendError != null) friendError = null },
                            label = "Имейл на близък",
                            keyboardType = KeyboardType.Email,
                            errorMessage = friendError
                        )
                        Button(
                            onClick = {
                                val clean = newFriendEmail.trim().lowercase()
                                if (clean.isEmpty() || !Patterns.EMAIL_ADDRESS.matcher(clean).matches()) {
                                    friendError = "Въведете валиден имейл адрес"
                                    return@Button
                                }
                                isAddingFriend = true
                                scope.launch {
                                    try {
                                        SafeHomeApi.addFriend(authToken, clean)
                                        newFriendEmail = ""
                                        friendError = null
                                        reloadFriends()
                                        Toast.makeText(context, "Близкият е добавен!", Toast.LENGTH_SHORT).show()
                                    } catch (e: Exception) {
                                        friendError = e.localizedMessage ?: "Грешка при добавяне"
                                    }
                                    isAddingFriend = false
                                }
                            },
                            shape = RoundedCornerShape(12.dp),
                            colors = ButtonDefaults.buttonColors(containerColor = C.Pine, contentColor = Color.White),
                            elevation = flatElevation(),
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(46.dp)
                        ) {
                            if (isAddingFriend) {
                                CircularProgressIndicator(color = Color.White, modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                            } else {
                                Text("Добави в списъка", style = T.Label)
                            }
                        }
                    }

                    Text("Моят списък (получават известие при мое падане)", style = T.Meta, color = C.Ink3, modifier = Modifier.padding(start = 4.dp))
                    if (friendsOverview.friends.isEmpty()) {
                        Column(modifier = Modifier.fillMaxWidth().panel().padding(16.dp)) {
                            Text("Все още нямаш добавени близки.", style = T.Body, color = C.Ink2)
                        }
                    } else {
                        Column(modifier = Modifier.fillMaxWidth().panel()) {
                            friendsOverview.friends.forEachIndexed { index, friend ->
                                if (index > 0) HorizontalDivider(color = C.Line)
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(horizontal = 16.dp, vertical = 12.dp),
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    StatusDot(if (friend.registered) C.Pine else C.Ink3.copy(alpha = 0.45f), 8.dp)
                                    Spacer(modifier = Modifier.width(12.dp))
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(friend.name, style = T.Body, fontWeight = FontWeight.Medium, color = C.Ink)
                                        Text(
                                            if (friend.registered) "${friend.email} · Активен" else "${friend.email} · Изчаква регистрация",
                                            style = T.Meta,
                                            color = C.Ink3
                                        )
                                    }
                                    IconButton(onClick = {
                                        scope.launch {
                                            try {
                                                SafeHomeApi.removeFriend(authToken, friend.id)
                                                reloadFriends()
                                            } catch (_: Exception) {
                                            }
                                        }
                                    }) {
                                        Icon(Icons.Default.Delete, contentDescription = "Премахни", tint = C.Ink3, modifier = Modifier.size(20.dp))
                                    }
                                }
                            }
                        }
                    }

                    Text("Хора, които наблюдавам", style = T.Meta, color = C.Ink3, modifier = Modifier.padding(start = 4.dp))
                    if (friendsOverview.watching.isEmpty()) {
                        Column(modifier = Modifier.fillMaxWidth().panel().padding(16.dp)) {
                            Text("Никой все още не те е добавил като свой близък.", style = T.Body, color = C.Ink2)
                        }
                    } else {
                        Column(modifier = Modifier.fillMaxWidth().panel()) {
                            friendsOverview.watching.forEachIndexed { index, person ->
                                if (index > 0) HorizontalDivider(color = C.Line)
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(horizontal = 16.dp, vertical = 12.dp),
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    StatusDot(if (person.emergencyActive) C.Alert else C.Pine, 8.dp)
                                    Spacer(modifier = Modifier.width(12.dp))
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(person.name, style = T.Body, fontWeight = FontWeight.Medium, color = C.Ink)
                                        Text(
                                            if (person.emergencyActive) "${person.email} · ОПАСНОСТ: ПАДАНЕ" else "${person.email} · Всичко е наред",
                                            style = T.Meta,
                                            color = if (person.emergencyActive) C.Alert else C.Ink3
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }
            else -> {
                val dayFormat = remember { SimpleDateFormat("d MMMM yyyy", Locale.getDefault()) }
                val timeFormat = remember { SimpleDateFormat("HH:mm", Locale.getDefault()) }
                val groups = history.groupBy { dayFormat.format(Date(it.dateTime)) }
                Column(
                    modifier = Modifier
                        .padding(innerPadding)
                        .fillMaxSize()
                        .verticalScroll(rememberScrollState())
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    if (history.isEmpty()) {
                        Text("Няма регистрирани падания", style = T.Body, color = C.Ink2, modifier = Modifier.padding(4.dp))
                    }
                    groups.entries.forEachIndexed { groupIndex, (day, items) ->
                        Text(
                            day,
                            style = T.Meta,
                            color = C.Ink3,
                            modifier = Modifier.padding(start = 4.dp, top = if (groupIndex == 0) 0.dp else 16.dp)
                        )
                        Column(modifier = Modifier.fillMaxWidth().panel()) {
                            items.forEachIndexed { index, item ->
                                if (index > 0) HorizontalDivider(color = C.Line)
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .heightIn(min = 64.dp)
                                        .padding(horizontal = 16.dp, vertical = 10.dp),
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Text(
                                        timeFormat.format(Date(item.dateTime)),
                                        style = T.Time,
                                        color = C.Ink2,
                                        modifier = Modifier.width(52.dp)
                                    )
                                    Column(modifier = Modifier.weight(1f)) {
                                        val titleText = if (item.memberName.isNotBlank() && item.memberName != personName) {
                                            "${item.memberName} · ${item.place}"
                                        } else {
                                            item.place
                                        }
                                        Text(titleText, style = T.Body, fontWeight = FontWeight.Medium, color = C.Ink)
                                        Text(
                                            if (item.watchSource) "Смарт часовник" else "Домашни сензори",
                                            style = T.Meta,
                                            color = C.Ink3
                                        )
                                        if (item.weatherSummary.isNotBlank()) {
                                            Text(item.weatherSummary, style = T.Meta, color = C.Ink2)
                                        }
                                        if (item.nearestHospital.isNotBlank()) {
                                            Text("Болница: ${item.nearestHospital}", style = T.Meta, color = C.Ink2)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun StatusPanel(
    fromWatch: Boolean,
    hall: Boolean,
    bedroom: Boolean,
    bath: Boolean,
    location: String
) {
    Column(modifier = Modifier.fillMaxWidth().panel()) {
        Column(modifier = Modifier.padding(20.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                StatusDot(C.Pine)
                Spacer(modifier = Modifier.width(8.dp))
                Text("Системата е активна", style = T.Label, color = C.Ink2)
            }
            Spacer(modifier = Modifier.height(6.dp))
            Text("Няма активна тревога", style = T.Display, color = C.Ink)
        }
        HorizontalDivider(color = C.Line)
        if (fromWatch) {
            Column(modifier = Modifier.padding(20.dp)) {
                Text("Местоположение", style = T.Meta, color = C.Ink3)
                Spacer(modifier = Modifier.height(4.dp))
                Text(location, style = T.Body, fontWeight = FontWeight.Medium, color = C.Ink)
            }
        } else {
            val planShape = RoundedCornerShape(8.dp)
            Row(
                modifier = Modifier
                    .padding(16.dp)
                    .fillMaxWidth()
                    .height(176.dp)
                    .clip(planShape)
                    .border(1.dp, C.LineStrong, planShape)
            ) {
                RoomTile("Хол", hall, Modifier.weight(1.15f).fillMaxHeight())
                Box(modifier = Modifier.width(1.dp).fillMaxHeight().background(C.LineStrong))
                Column(modifier = Modifier.weight(1f).fillMaxHeight()) {
                    RoomTile("Спалня", bedroom, Modifier.weight(1f).fillMaxWidth())
                    HorizontalDivider(color = C.LineStrong)
                    RoomTile("Баня", bath, Modifier.weight(1f).fillMaxWidth())
                }
            }
        }
    }
}

@Composable
private fun RoomTile(name: String, active: Boolean, modifier: Modifier = Modifier) {
    val bg by animateColorAsState(if (active) C.PineSoft else C.Surface, tween(250), label = "Room")
    Column(
        modifier = modifier.background(bg).padding(16.dp),
        verticalArrangement = Arrangement.SpaceBetween
    ) {
        Text(name, style = T.Label, color = C.Ink)
        Row(verticalAlignment = Alignment.CenterVertically) {
            StatusDot(if (active) C.Pine else C.Ink3.copy(alpha = 0.45f), 6.dp)
            Spacer(modifier = Modifier.width(6.dp))
            Text(
                if (active) "Активна" else "Пасивна",
                style = T.Meta,
                color = if (active) C.Pine else C.Ink3
            )
        }
    }
}

@Composable
private fun AlertPanel(
    memberName: String,
    place: String,
    time: String,
    source: String,
    weatherSummary: String,
    nearestHospital: String,
    emergencyPhone: String,
    vibrating: Boolean,
    onCall: () -> Unit,
    onOpenHospital: (() -> Unit)?,
    onStopSound: () -> Unit,
    onCancel: () -> Unit
) {
    val shape = RoundedCornerShape(16.dp)
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(C.Alert)
            .padding(20.dp)
    ) {
        Text(
            if (memberName.isNotBlank()) "Опасност: $memberName" else "Опасност: падане",
            style = T.Display,
            color = Color.White
        )
        Spacer(modifier = Modifier.height(6.dp))
        Text(
            listOf(place, time, source).filter { it.isNotEmpty() }.joinToString(" · "),
            style = T.Label,
            color = Color.White.copy(alpha = 0.85f)
        )
        if (weatherSummary.isNotBlank() || nearestHospital.isNotBlank()) {
            Spacer(modifier = Modifier.height(12.dp))
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(12.dp))
                    .background(Color.Black.copy(alpha = 0.18f))
                    .padding(12.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                if (weatherSummary.isNotBlank()) {
                    Text(
                        "Време навън: $weatherSummary",
                        style = T.Label,
                        color = Color.White
                    )
                }
                if (nearestHospital.isNotBlank()) {
                    Text(
                        "Най-близка болница: $nearestHospital",
                        style = T.Label,
                        color = Color.White
                    )
                }
            }
        }
        Spacer(modifier = Modifier.height(16.dp))
        Button(
            onClick = onCall,
            shape = RoundedCornerShape(12.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Color.White, contentColor = C.Alert),
            elevation = flatElevation(),
            modifier = Modifier
                .fillMaxWidth()
                .height(48.dp)
        ) {
            Text("Обади се на $emergencyPhone", style = T.Body, fontWeight = FontWeight.SemiBold)
        }
        if (onOpenHospital != null) {
            Spacer(modifier = Modifier.height(8.dp))
            OutlinedButton(
                onClick = onOpenHospital,
                shape = RoundedCornerShape(12.dp),
                border = ButtonDefaults.outlinedButtonBorder(true).copy(
                    brush = androidx.compose.ui.graphics.SolidColor(Color.White.copy(alpha = 0.65f))
                ),
                colors = ButtonDefaults.outlinedButtonColors(contentColor = Color.White),
                modifier = Modifier
                    .fillMaxWidth()
                    .height(44.dp)
            ) { Text("Маршрут до болницата", style = T.Label) }
        }
        Spacer(modifier = Modifier.height(8.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (vibrating) {
                OutlinedButton(
                    onClick = onStopSound,
                    shape = RoundedCornerShape(12.dp),
                    border = ButtonDefaults.outlinedButtonBorder(true).copy(
                        brush = androidx.compose.ui.graphics.SolidColor(Color.White.copy(alpha = 0.5f))
                    ),
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = Color.White),
                    modifier = Modifier.weight(1f).height(44.dp)
                ) { Text("Спри звука", style = T.Label) }
            }
            OutlinedButton(
                onClick = onCancel,
                shape = RoundedCornerShape(12.dp),
                border = ButtonDefaults.outlinedButtonBorder(true).copy(
                    brush = androidx.compose.ui.graphics.SolidColor(Color.White.copy(alpha = 0.5f))
                ),
                colors = ButtonDefaults.outlinedButtonColors(contentColor = Color.White),
                modifier = Modifier.weight(1f).height(44.dp)
            ) { Text("Отмени", style = T.Label) }
        }
    }
}

@Suppress("MissingPermission")
fun showFallNotification(context: Context, event: FallEvent) {
    try {
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                FALL_CHANNEL_ID,
                "Спешни известия",
                NotificationManager.IMPORTANCE_HIGH
            ).apply {
                description = "Известия при регистрирано падане"
                enableVibration(true)
            }
            nm.createNotificationChannel(channel)
        }

        val openIntent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pendingIntent = PendingIntent.getActivity(
            context,
            0,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val title = if (event.memberName.isNotBlank()) {
            "ОПАСНОСТ: ${event.memberName} падна!"
        } else {
            "ОПАСНОСТ: Регистрирано падане!"
        }
        val details = buildList {
            if (event.place.isNotBlank()) add("Място: ${event.place}")
            if (event.weatherSummary.isNotBlank()) add("Време: ${event.weatherSummary}")
            if (event.nearestHospital.isNotBlank()) add("Болница: ${event.nearestHospital}")
        }.joinToString("\n")

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(context, FALL_CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(context)
        }

        val notification = builder
            .setSmallIcon(android.R.drawable.ic_dialog_alert)
            .setContentTitle(title)
            .setContentText(details.ifBlank { event.place })
            .setStyle(Notification.BigTextStyle().bigText(details.ifBlank { event.place }))
            .setContentIntent(pendingIntent)
            .setAutoCancel(true)
            .build()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        nm.notify(event.id.hashCode(), notification)
        nm.notify(event.id.hashCode(), notification)
    } catch (_: Exception) {
    }
}

@Suppress("MissingPermission")
fun playAlertAndVibrate(context: Context) {
    try {
        val vibrator = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            (context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as VibratorManager).defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            context.getSystemService(Context.VIBRATOR_SERVICE) as Vibrator
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            vibrator.vibrate(VibrationEffect.createOneShot(450, VibrationEffect.DEFAULT_AMPLITUDE))
        } else {
            @Suppress("DEPRECATION")
            vibrator.vibrate(450)
        }
        if (currentAlertRingtone == null || currentAlertRingtone?.isPlaying == false) {
            val alertUri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
                ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)
            currentAlertRingtone = RingtoneManager.getRingtone(context, alertUri)
            currentAlertRingtone?.play()
        }
    } catch (_: Exception) {
    }
}

@Suppress("MissingPermission")
fun stopAlertAndVibrate(context: Context) {
    try {
        currentAlertRingtone?.stop()
        currentAlertRingtone = null
        val vibrator = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            (context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as VibratorManager).defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            context.getSystemService(Context.VIBRATOR_SERVICE) as Vibrator
        }
        vibrator.cancel()
    } catch (_: Exception) {
    }
}