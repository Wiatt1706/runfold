/**
 * Runfold — Android Project Hardening & Release Preparation Script
 * Runs right after `npx cap add android && npx cap sync android` (locally or in GitHub Actions):
 *  1. Patches AndroidManifest.xml with cleartext LAN support, networkSecurityConfig, and Android 13+ notification permissions
 *  2. Creates res/xml/network_security_config.xml
 *  3. Creates crisp monochrome notification vector icon res/drawable/ic_stat_autoforge.xml
 *  4. Copies brand launcher icon (assets/ic_launcher.png) across mipmap densities
 *  5. Injects versionName / numeric versionCode and release signing config into android/app/build.gradle
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const mobileRoot = path.resolve(__dirname, '..')
const androidRoot = path.join(mobileRoot, 'android')
const appDir = path.join(androidRoot, 'app')
const mainDir = path.join(appDir, 'src', 'main')
const resDir = path.join(mainDir, 'res')

if (!fs.existsSync(appDir)) {
  console.error('ERROR: mobile-app/android directory not found. Run `npx cap add android` first.')
  process.exit(1)
}

const pkg = JSON.parse(fs.readFileSync(path.join(mobileRoot, 'package.json'), 'utf8'))
const version = (process.env.APP_VERSION || pkg.version || '2.2.0').replace(/^v/i, '')
const [maj = 2, min = 2, pat = 0] = version.split('.').map((n) => parseInt(n, 10) || 0)
const versionCode = maj * 10000 + min * 100 + pat

console.log(`Preparing Android project for Runfold v${version} (versionCode=${versionCode})...`)

// Read only the clip description until a new copy occurs. Register before
// BridgeActivity creates its bridge, including on repeated cap sync builds.
const javaDir = path.join(mainDir, 'java', 'studio', 'autoforge', 'companion')
const activityFile = path.join(javaDir, 'MainActivity.java')
const activity = fs.readFileSync(activityFile, 'utf8')
if (!activity.includes('registerPlugin(ClipVersionPlugin.class)')) {
  const declaration = 'public class MainActivity extends BridgeActivity {'
  if (!activity.includes(declaration) || activity.includes('void onCreate(')) {
    throw new Error('Check MainActivity before registering ClipVersionPlugin')
  }
  fs.writeFileSync(activityFile, activity.replace(declaration, declaration + `
    @Override
    public void onCreate(android.os.Bundle state) {
        registerPlugin(ClipVersionPlugin.class);
        super.onCreate(state);
    }
`))
}
fs.copyFileSync(path.join(__dirname, 'ClipVersionPlugin.java'), path.join(javaDir, 'ClipVersionPlugin.java'))
for (const file of ['ScreenSharePlugin', 'ScreenShareService', 'RemoteTouchService', 'PhonePeer']) {
  fs.copyFileSync(path.join(__dirname, file + '.java'), path.join(javaDir, file + '.java'))
}
const mainActivity = fs.readFileSync(activityFile, 'utf8')
if (!mainActivity.includes('registerPlugin(ScreenSharePlugin.class)')) {
  fs.writeFileSync(activityFile, mainActivity.replace('registerPlugin(ClipVersionPlugin.class);',
    'registerPlugin(ClipVersionPlugin.class);\n        registerPlugin(ScreenSharePlugin.class);'))
}

// 1. Write res/xml/network_security_config.xml
const xmlDir = path.join(resDir, 'xml')
fs.mkdirSync(xmlDir, { recursive: true })
fs.writeFileSync(path.join(xmlDir, 'runfold_touch.xml'), `<accessibility-service xmlns:android="http://schemas.android.com/apk/res/android"
    android:description="@string/runfold_touch_description"
    android:accessibilityFeedbackType="feedbackGeneric"
    android:canRetrieveWindowContent="false"
    android:canPerformGestures="true" />`)
fs.writeFileSync(path.join(resDir, 'values', 'runfold_touch.xml'), `<resources>
    <string name="runfold_touch_label">Runfold 远程触控</string>
    <string name="runfold_touch_description">仅在你共享屏幕并允许触控时，接收已授权电脑的点击、滑动和导航操作。可随时在通知中停止共享。</string>
</resources>`)
fs.writeFileSync(
  path.join(xmlDir, 'network_security_config.xml'),
  `<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
    <base-config cleartextTrafficPermitted="true">
        <trust-anchors>
            <certificates src="system" />
        </trust-anchors>
    </base-config>
</network-security-config>
`,
  'utf8'
)

// 2. Write crisp monochrome Runfold vector notification icon (res/drawable/ic_stat_autoforge.xml)
const drawableDir = path.join(resDir, 'drawable')
fs.mkdirSync(drawableDir, { recursive: true })
fs.writeFileSync(
  path.join(drawableDir, 'ic_stat_autoforge.xml'),
  `<?xml version="1.0" encoding="utf-8"?>
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="24dp"
    android:height="24dp"
    android:viewportWidth="24"
    android:viewportHeight="24">
    <path
        android:fillColor="#FFFFFFFF"
        android:pathData="M22.35,3.2Q23.48,2.94 22.74,3.86L11.4,18.22Q10.98,18.75 10.24,18.9L1.81,20.73Q0.87,20.96 1.3,20.06L3.6,15.28Q3.88,14.67 4.58,14.37L14.25,10.15 4.97,9.7Q4.18,9.67 4.63,8.93L6.01,6.83Q6.37,6.29 7.11,6.14Z" />
</vector>
`,
  'utf8'
)

// 3. Copy brand launcher PNG icon + safe-zone adaptive foreground into mipmap folders
const srcLauncher = path.join(mobileRoot, 'assets', 'ic_launcher.png')
const srcForeground = path.join(mobileRoot, 'assets', 'ic_launcher_foreground.png')
if (fs.existsSync(srcLauncher)) {
  const mipmaps = ['mipmap-mdpi', 'mipmap-hdpi', 'mipmap-xhdpi', 'mipmap-xxhdpi', 'mipmap-xxxhdpi']
  for (const mm of mipmaps) {
    const targetDir = path.join(resDir, mm)
    if (fs.existsSync(targetDir)) {
      fs.copyFileSync(srcLauncher, path.join(targetDir, 'ic_launcher.png'))
      fs.copyFileSync(srcLauncher, path.join(targetDir, 'ic_launcher_round.png'))
      fs.copyFileSync(fs.existsSync(srcForeground) ? srcForeground : srcLauncher, path.join(targetDir, 'ic_launcher_foreground.png'))
    }
  }
  console.log('Applied flagship Apple/Google brand launcher icons to Android mipmap folders.')
}

// 3b. Deep sapphire-obsidian background for Android adaptive icon
const bgColorPath = path.join(resDir, 'values', 'ic_launcher_background.xml')
if (fs.existsSync(bgColorPath)) {
  fs.writeFileSync(
    bgColorPath,
    `<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <color name="ic_launcher_background">#F3F7FF</color>\n</resources>\n`,
    'utf8'
  )
}

// 4. Patch AndroidManifest.xml
const manifestPath = path.join(mainDir, 'AndroidManifest.xml')
let manifest = fs.readFileSync(manifestPath, 'utf8')

const requiredPerms = [
  'android.permission.FOREGROUND_SERVICE',
  'android.permission.FOREGROUND_SERVICE_MEDIA_PROJECTION',
  'android.permission.INTERNET',
  'android.permission.ACCESS_NETWORK_STATE',
  'android.permission.CAMERA',
  'android.permission.RECORD_AUDIO',
  'android.permission.MODIFY_AUDIO_SETTINGS',
  'android.permission.POST_NOTIFICATIONS',
  'android.permission.VIBRATE',
  'android.permission.WAKE_LOCK',
  'android.permission.REQUEST_INSTALL_PACKAGES',
]

for (const perm of requiredPerms) {
  if (!manifest.includes(perm)) {
    manifest = manifest.replace(
      '<application',
      `    <uses-permission android:name="${perm}" />\n\n    <application`
    )
  }
}

if (!manifest.includes('android:usesCleartextTraffic')) {
  manifest = manifest.replace(
    '<application',
    '<application\n        android:usesCleartextTraffic="true"'
  )
}
if (!manifest.includes('android:networkSecurityConfig')) {
  manifest = manifest.replace(
    '<application',
    '<application\n        android:networkSecurityConfig="@xml/network_security_config"'
  )
}

if (!manifest.includes('.ScreenShareService')) {
  manifest = manifest.replace('</application>', `
        <service android:name=".ScreenShareService" android:exported="false"
            android:stopWithTask="true" android:foregroundServiceType="mediaProjection" />
        <service android:name=".RemoteTouchService" android:exported="true"
            android:permission="android.permission.BIND_ACCESSIBILITY_SERVICE"
            android:label="@string/runfold_touch_label">
            <intent-filter><action android:name="android.accessibilityservice.AccessibilityService" /></intent-filter>
            <meta-data android:name="android.accessibilityservice" android:resource="@xml/runfold_touch" />
        </service>
    </application>`)
}
fs.writeFileSync(manifestPath, manifest, 'utf8')
console.log('Patched AndroidManifest.xml with cleartext LAN + notification permissions.')

// 5. Patch android/app/build.gradle (versionCode, versionName, and release signing)
const keystorePath = (process.env.ANDROID_KEYSTORE_PATH || '').trim()
const signingRequired = ['1', 'true', 'yes'].includes((process.env.ANDROID_SIGNING_REQUIRED || '').trim().toLowerCase())
const keystoreConfigured = Boolean(keystorePath && fs.existsSync(keystorePath))
if (signingRequired && !keystoreConfigured) {
  throw new Error('ANDROID_SIGNING_REQUIRED is enabled but ANDROID_KEYSTORE_PATH is missing or unreadable')
}
if (keystoreConfigured && (!process.env.ANDROID_KEYSTORE_PASSWORD || !process.env.ANDROID_KEY_ALIAS || !process.env.ANDROID_KEY_PASSWORD)) {
  throw new Error('Android release keystore requires ANDROID_KEYSTORE_PASSWORD, ANDROID_KEY_ALIAS and ANDROID_KEY_PASSWORD')
}
if (!keystoreConfigured && !signingRequired) {
  console.warn('Android release signing is not configured; Gradle will fall back to debug signing. Set ANDROID_SIGNING_REQUIRED=true for production.')
}

const gradlePath = path.join(appDir, 'build.gradle')
let gradle = fs.readFileSync(gradlePath, 'utf8')
if (!gradle.includes('io.github.webrtc-sdk:android:')) {
  gradle = gradle.replace('dependencies {', "dependencies {\n    implementation 'io.github.webrtc-sdk:android:150.7871.10'")
}

gradle = gradle.replace(/versionCode\s+\d+/, `versionCode ${versionCode}`)
gradle = gradle.replace(/versionName\s+"[^"]*"/, `versionName "${version}"`)

if (!gradle.includes('AUTOFORGE_RELEASE_SIGNING')) {
  const signingSnippet = `
    // AUTOFORGE_RELEASE_SIGNING
    def releaseKeystorePath = System.getenv("ANDROID_KEYSTORE_PATH")
    def releaseKeystoreConfigured = releaseKeystorePath && new File(releaseKeystorePath).exists()
    def releaseSigningRequired = (System.getenv("ANDROID_SIGNING_REQUIRED") ?: "").trim().toLowerCase() in ["1", "true", "yes"]
    if (releaseSigningRequired && !releaseKeystoreConfigured) {
        throw new GradleException("ANDROID_SIGNING_REQUIRED is enabled but ANDROID_KEYSTORE_PATH is missing or unreadable")
    }
    signingConfigs {
        if (releaseKeystoreConfigured) {
            release {
                def storePass = System.getenv("ANDROID_KEYSTORE_PASSWORD")
                def keyAliasValue = System.getenv("ANDROID_KEY_ALIAS")
                def keyPass = System.getenv("ANDROID_KEY_PASSWORD")
                if (!storePass || !keyAliasValue || !keyPass) {
                    throw new GradleException("Missing ANDROID_KEYSTORE_PASSWORD / ANDROID_KEY_ALIAS / ANDROID_KEY_PASSWORD")
                }
                storeFile file(releaseKeystorePath)
                storePassword storePass
                keyAlias keyAliasValue
                keyPassword keyPass
            }
        }
    }
`
  gradle = gradle.replace('buildTypes {', `${signingSnippet}\n    buildTypes {`)
  gradle = gradle.replace(
    /buildTypes\s*\{\s*release\s*\{/,
    `buildTypes {\n        release {\n            signingConfig (releaseKeystoreConfigured ? signingConfigs.release : signingConfigs.debug)`
  )
}

fs.writeFileSync(gradlePath, gradle, 'utf8')
console.log('Patched android/app/build.gradle (versionName, versionCode, signingConfig).')

// 6. Prefer Maven Central mirrors so CI builds never fail with HTTP 429 rate limits.
// Keep the official mavenCentral() as the final fallback.
const MAVEN_MIRRORS = [
  'https://maven-central.storage-download.googleapis.com/maven2/',
  'https://maven.aliyun.com/repository/public',
]
function patchMavenMirrors(file) {
  if (!fs.existsSync(file)) return
  const raw = fs.readFileSync(file, 'utf8')
  if (raw.includes('maven-central.storage-download.googleapis.com')) return
  const next = raw.replace(/^(\s*)mavenCentral\(\)/gm, (_, indent) =>
    MAVEN_MIRRORS.map((url) => `${indent}maven { url "${url}" }`).join('\n') + `\n${indent}mavenCentral()`
  )
  if (next !== raw) {
    fs.writeFileSync(file, next, 'utf8')
    console.log(`Patched ${path.relative(mobileRoot, file)} with Maven Central mirrors.`)
  }
}
patchMavenMirrors(path.join(androidRoot, 'build.gradle'))
patchMavenMirrors(path.join(androidRoot, 'settings.gradle'))
console.log('Android preparation complete!')
