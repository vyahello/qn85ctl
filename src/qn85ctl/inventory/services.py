"""Component knowledge base: classify `applist` entries by role.

Classification is based on package-ID naming only, so it is INFERRED, never
measured. "Protected" means qn85ctl will never recommend touching it. The
first matching rule wins, and protection rules come first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from qn85ctl.core.models import PackageEntry


@dataclass(frozen=True, slots=True)
class Rule:
    category: str
    pattern: re.Pattern[str]
    protected: bool
    purpose: str


def _r(cat: str, pat: str, protected: bool, purpose: str) -> Rule:
    return Rule(cat, re.compile(pat, re.IGNORECASE), protected, purpose)


# Apps you use are configured per user (`qn85ctl config protect <app>`), not hardcoded.
# They are classified first as "owner-app" and are never suggested for removal.

RULES: list[Rule] = [
    _r("app-runtime", r"(aria-(engine|dummy)|lib-ariafw|cobalt-(yt|yttv|ytkids)$)", True, "Runtime for Apple TV / YouTube apps"),
    _r("core-home-ui", r"(coba\.newhome|home\.(sidebar|media)|widget\.container|quickpanel|org\.volt\.apps|smarthub|coba\.setting|org\.tizen\.menu$|homesetting|shortcut|notification|alert-syspopup|dpm-syspopup|app-selector|RunningApps|org\.tizen\.wizard|ug-load|function-osd|volume-)", True, "Smart Hub / CoBA Home, menus and system UI"),
    _r("web-runtime", r"(chromium-efl|webappservice|litewebappservice|org\.tizen\.was-|safLaunchBridge|SAFCommonPlugin|hybrid-aot|dotnet-policy|lightweight-node)", True, "Tizen Web Runtime / app launching"),
    _r("av-hdmi-cec", r"(hdmi|cec|passthru|AVControl|tv-viewer|av-sync|SMSourceAPP|autoswitch|channel-|\.epg$|coba\.epg|video-player|photo-player|bmplayer|pvr|hbbtv|antenna|broadcastingmenu|ci-app|stand-by-scan|tv-scheduler|schedule-manager|usb-sound|aisound|graphiczoom|DynamicFilter|demo-player-tv$)", True, "Video, audio, HDMI/CEC and tuner services"),
    _r("network", r"(network|NetworkSpeaker|rm-network|rs-network|p2p-asm|connection-guide|ScreenMirroring|dmr_service|multiscreen|remoteapp|SmartControlService|rct-|org\.tizen\.bt|btspeaker)", True, "Network, Bluetooth, casting and remote-control services"),
    _r("input-accessibility", r"(5-way|SmartRC|hotkey|isf-kbd|screen-reader|tts-engine|usb-launcher|UsbCameraApp|camera-launcher)", True, "Remote control input and accessibility"),
    _r("package-update-security", r"(\.swu|was-appupdate|was-builtinupgrade|tv\.store$|billing|CSBilling|smart_security|sealayer|dseal|knox|termsclient|privacychoice|PrivacyChoices|samsung-account|CSAccount|coba\.samsungaccount|org\.tizen\.sso|ssoservice|samsung-pass|samsung-service-manager|account-extra|WebAccountExtension|provider-resetpsid|registertv|registerav|register-device)", True, "Package management, firmware update, security and account services"),
    _r("system-maintenance", r"(factory|AgingApp|maintenance-mode|SelfDiagnosis|TVDeviceCare|cloning|ephotel-cloning|easy-support|request-support|remote-management|rdm-client|smarthub-reset|was-reset|mbr-|appinfoviewer|widget_viewer_sdk|hdmi-troubleshooting|welcome-mode|nagsam|remote-service-logging|vd-sc-client|sdm$)", True, "Diagnostics, support, factory and service tooling — never touch"),
    _r("advertising-analytics", r"(adplatform|ad-web-framework|adagent|adplayer|targeted-ad|samsung-analytics|canalysis|\.acr$|iacr|contents-recognition|nvision-analysis|screen-analysis|content-grab|grab-control|mtm-banner|emergency-log-transmitter|rm-survey|activity-inference|user-presence)", False, "Advertising, viewing-data (ACR) and analytics"),
    _r("preview-recommendation", r"(preview-|tvkey-preview|userPreview|content-tiles|utterance-recommender|waapp-contents|contentimageapp|content-panel|content-continuity|pvod|searchall|fuzzy-search|tvplus|music-flex|mycontents|reminder|ezcalapp|sboard|weather-viewer)", False, "Content previews, recommendations, search and Smart Hub content"),
    _r("smartthings-iot", r"(smartthings|iot-|iotwidget|aov-|ocf-d2d|easysetup|mobilebff|mviotcamera|wifi-motion|nfc-|digitalbutler|samsungdex|coba\.(msview|mvmobile|mvcontents|mvicon|multiscreen|pconscreen|remoteworkspace|usbcam|vrview|edenview|viewdb)|multiviewsetupapp|home\.work|remotepc|UsbSyncDisplay|samsung-cloud|coss|csfs|csft|csfw|csa$|cis|cms-|mde-framework|mcf-service|qse-daemon|qsymphony|ContentServiceManager|comss|slive|airplay)", False, "SmartThings, IoT, multi-device and mobile connectivity"),
    _r("voice-assistant", r"(bixby|alexa|google-(assistant|fullscreen)|wakeup-engine|voice|stt-client|farfield|salute-|multi-assistant|intelligent-action|action-planner|aifw|aispeaker|aitech|context-aware|autofill|gsl-|stt|vif$)", False, "Voice assistants, wake-word engines and AI context services"),
    _r("ambient-art", r"(ambient|\.art$|art-app|coba\.art|cinemagraph|-tpl$|home\.art|glscreensaver|spotlight-ss|weather-tpl|rscm)", False, "Ambient mode, Art and screensaver content"),
    _r("gaming", r"(gaming|gamebar|gamehome|home\.game|ghdaemon|ghservice|cobalt-(stadia|gpm)|arkwheel)", False, "Gaming Hub and cloud gaming"),
    _r("help-docs", r"(emanual|remoteguide)", False, "e-Manual and on-screen help"),
    _r("hotel-enterprise", r"(\.ep[-.]|^ep-|ep-hotel|plateau|hotel|automation-|internal-demo|picture-test|sound-test|video-test|loggerwindow|heremaps|samsunghealth|2022ePop)", False, "Hotel/enterprise/demo profiles (normally dormant on consumer TVs)"),
]


@dataclass(frozen=True, slots=True)
class Classified:
    entry: PackageEntry
    category: str
    protected: bool
    purpose: str

    def to_dict(self) -> dict:
        return {"name": self.entry.name, "app_id": self.entry.app_id, "category": self.category,
                "protected": self.protected, "purpose": self.purpose, "provenance": "inferred"}


def classify_entry(entry: PackageEntry, protected_apps: frozenset[str] | set[str] = frozenset()) -> Classified:
    if entry.app_id in protected_apps or entry.app_id.split(".")[0] in protected_apps:
        return Classified(entry, "owner-app", True, "Application you use (protected in config)")
    for rule in RULES:
        if rule.pattern.search(entry.app_id):
            return Classified(entry, rule.category, rule.protected, rule.purpose)
    return Classified(entry, "uncategorized", True, "Purpose unknown — treated as protected")


def classify_all(entries: list[PackageEntry], protected_apps: frozenset[str] | set[str] = frozenset()) -> list[Classified]:
    return [classify_entry(e, protected_apps) for e in entries]


def protected_set(user_apps, configured: list[str]) -> set[str]:
    """Expand configured entries (tizen id, package id, store id or title) to tizen+package ids."""
    want = {c.casefold() for c in configured}
    out: set[str] = set()
    for a in user_apps:
        keys = {a.tizen_id.casefold(), a.package_id.casefold(), a.app_id.casefold(), a.title.casefold(),
                a.run_title.casefold()}
        if keys & want:
            out |= {a.tizen_id, a.package_id}
    out |= {c for c in configured if "." in c}  # system/package ids configured directly
    return out
