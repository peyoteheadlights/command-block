# kotlinx.serialization, OkHttp, Firebase and ML Kit ship their own rules.
# The app's own models are in core/ and are @Serializable, which those cover.

# WebRTC's native code calls its Java classes by name and its AAR ships no rules.
-keep class org.webrtc.** { *; }
