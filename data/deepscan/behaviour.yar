// Command Block behaviour check. Each rule looks inside one Java class
// file for code that normal mods and plugins rarely have. A match is
// "Worth a look", never proof of malware.
//
// Each rule's "words" meta is the strings.json key the apps show.

rule loads_code_from_the_internet
{
    meta:
        words = "deepscan.rule.loads_code"
    strings:
        $loader = "java/net/URLClassLoader"
        $http = /https?:\/\/[a-zA-Z0-9.\-]{4,}/
        $find = "loadClass"
        $call = "java/lang/reflect/Method"
    condition:
        uint32be(0) == 0xCAFEBABE and $loader and $http and $find and $call
}

rule starts_a_program
{
    meta:
        words = "deepscan.rule.starts_program"
    strings:
        $runtime = "java/lang/Runtime"
        $exec = "exec"
        $builder = "java/lang/ProcessBuilder"
        $powershell = /-enc(odedcommand)? |-w(indowstyle)? hidden|Invoke-WebRequest|Invoke-Expression|DownloadString|DownloadFile|Start-Process|Add-MpPreference/ nocase
        $tools = /\b(curl|wget|certutil|bitsadmin|mshta|regsvr32|schtasks|vssadmin)\b/ nocase
        $hide = /attrib \+h|reg add/ nocase
    condition:
        uint32be(0) == 0xCAFEBABE
        and (($runtime and $exec) or $builder)
        and any of ($powershell, $tools, $hide)
}

rule reads_login_files
{
    meta:
        words = "deepscan.rule.login_files"
    strings:
        $leveldb = /Local Storage.{1,2}leveldb/
        $discord = /[\\\/](discord|discordcanary|discordptb|Lightcord)[\\\/]/ nocase
        $login_data = "Login Data"
        $cookies = /(Network.{1,2})?Cookies\b/
        $browser = /(Google.{1,2}Chrome|BraveSoftware|Microsoft.{1,2}Edge|Opera Software|Mozilla.{1,2}Firefox)/
        $launcher = /launcher_(accounts|profiles|accounts_microsoft_store)\.json/
        $lunar = /\.lunarclient|lunarclient.{1,2}settings/ nocase
        $feather = "feather/accounts" nocase
        $essential = /essential.{1,2}microsoft_accounts\.json/ nocase
        $tlauncher = "TlauncherProfiles.json" nocase
    condition:
        uint32be(0) == 0xCAFEBABE
        and ($leveldb or ($login_data and $browser) or ($cookies and $browser)
             or $launcher or $lunar or $feather or $essential or $tlauncher
             or ($discord and ($leveldb or $login_data)))
}

rule sends_to_a_discord_webhook
{
    meta:
        words = "deepscan.rule.webhook"
    strings:
        $hook = /discord(app)?\.com\/api\/webhooks\/[0-9]{17,20}\/[A-Za-z0-9_\-]{30,}/
    condition:
        uint32be(0) == 0xCAFEBABE and $hook
}

rule hides_encoded_code
{
    meta:
        words = "deepscan.rule.hidden_code"
    strings:
        // Base64 of the first bytes of a Java class, a jar or zip, and a Windows program.
        $class = "yv66vg"
        $zip = "UEsDBBQ"
        $exe = "TVqQAAMAAAAEAAAA"
    condition:
        uint32be(0) == 0xCAFEBABE and any of them
}

rule can_shut_down_the_server
{
    meta:
        words = "deepscan.rule.shuts_down"
    strings:
        // Whole entries of the class file's constant pool: a 01 tag, the
        // length, then the text. So "exit" inside "onExit" doesn't count.
        $system = { 01 00 10 6A 61 76 61 2F 6C 61 6E 67 2F 53 79 73 74 65 6D }       // java/lang/System
        $runtime = { 01 00 11 6A 61 76 61 2F 6C 61 6E 67 2F 52 75 6E 74 69 6D 65 }  // java/lang/Runtime
        $exit = { 01 00 04 65 78 69 74 }      // exit
        $halt = { 01 00 04 68 61 6C 74 }      // halt
        $int_void = { 01 00 04 28 49 29 56 }  // (I)V, a method that takes an int and returns nothing
        // A class with "public static void main(String[])" is a command-line
        // tool packed in the jar, and ending the process is normal there.
        // WorldEdit, CoreProtect and Multiverse-Core all carry one.
        $main = { 01 00 04 6D 61 69 6E }      // main
        $main_args = { 01 00 16 28 5B 4C 6A 61 76 61 2F 6C 61 6E 67 2F 53 74 72 69 6E 67 3B 29 56 }  // ([Ljava/lang/String;)V
        // Library classes whose whole job is ending the process: Guava's
        // uncaught-error helper, Kotlin's exitProcess() and JUnit's. Many
        // jars carry a copy, and the copy alone does nothing. Javassist's
        // MapMaker has a field named "exit", which looks the same here.
        $guava = "google/common/util/concurrent/UncaughtExceptionHandlers"
        $kotlin = "kotlin/system/ProcessKt"
        $junit = "junit/internal/RealSystem"
        $javassist = "javassist/bytecode/stackmap/MapMaker"
    condition:
        uint32be(0) == 0xCAFEBABE and $int_void
        and (($system and $exit) or ($runtime and ($exit or $halt)))
        and not ($main and $main_args)
        and not any of ($guava, $kotlin, $junit, $javassist)
}

rule phones_home
{
    meta:
        words = "deepscan.rule.phones_home"
    strings:
        // A web address that is a whole constant on its own: the next byte
        // is the tag of the next constant pool entry. Image links, %s
        // templates and link patterns have a dot, % or ? in the path, so
        // they don't count, and neither does bStats' "%s" address.
        $address = /https?:\/\/[a-zA-Z0-9.\-]{4,}(\/[a-zA-Z0-9_\-\/]*)?[\x01-\x14]/
        // Sends a body: old Java, Java 11+ and OkHttp.
        $send_old = "setDoOutput"
        $send_new = "java/net/http/HttpRequest$BodyPublishers"
        $send_okhttp = "okhttp3/RequestBody"
        // Runs again and again on a timer.
        $timer = /scheduleAtFixedRate|scheduleWithFixedDelay|runTaskTimer|runAtFixedRate|java\/util\/Timer\x01/
    condition:
        uint32be(0) == 0xCAFEBABE and $address and $timer
        and any of ($send_*)
}
