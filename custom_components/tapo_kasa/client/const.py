"""Constants of the Tapo / Kasa client.

Ports, time limits, size bounds, the secret the firmware shares and device
error codes used by the modules of the client. This module imports nothing
from the package, so every other module can rely on it.

The error codes are the integers a device returns in the error_code member of
its answers. Only the codes the client reacts to are named here; any other
code is reported to the caller as it is.

A code means different things depending on where it appears: at the top of
an answer, where it tells a lost session or refused credentials, in the
answer of one method of a batch, or in the answer a hub relays for a device
paired with it, where a camera hub also reports in its own codes that the
paired device does not have a method. One table per class of failure and
per place says which codes belong to it.
"""

from typing import Final

# Time limit in seconds of one HTTP exchange, covering the connection, the TLS
# negotiation, the request and the complete answer.
DEFAULT_TIMEOUT: Final = 10.0

# Attempts added to the first one when a read fails in a way another attempt
# can clear: a read is repeated once, then the poll fails.
DEFAULT_RETRIES: Final = 1

# Pause in seconds before a retry that needs a new session, which gives the
# device time to drop the previous one.
RETRY_PAUSE: Final = 1.0

# Pause in seconds before a read is sent again after its connection broke or
# a device too busy to answer turned it down with a server error, which gives
# the device a moment without holding the poll up.
CONNECTION_PAUSE: Final = 0.25

# Time limit in seconds of a slow read of a hub, such as a read relayed to a
# paired device that may be asleep. It stays below the interval of the state
# poll of a hub, so that a slow read never holds the connection across a
# poll; a read cut short only fails for that query.
SLOW_READ_TIMEOUT: Final = 4.0

# Seconds during which no login is sent to a device that suspended its logins
# without telling for how long: the half hour such a suspension lasts on the
# devices that tell it, which the integration also waits before it tries a
# device again. The client assumes it and says so in the log.
LOCKOUT_DELAY: Final = 1800

# Seconds in a minute, the unit in which SPAKE2+ devices tell a lockout, and
# in which the log and the repair issues tell how long logins stay suspended.
MINUTE: Final = 60

# Cookie, or attribute of the session cookie, by which a device of the SMART
# dialect announces the lifetime of a KLAP or AES session in seconds.
LIFETIME_COOKIE: Final = "TIMEOUT"

# Lifetime in seconds of such a session whose device announces none or
# something unusable, which is also the longest lifetime accepted: no device
# announces more, and a session renewed daily costs next to nothing.
DEFAULT_SESSION_LIFETIME: Final = 86400

# Seconds taken off the announced lifetime of such a session, because the
# clock of a device drifts and a session renewed early costs less than a
# refused request. A lifetime shorter than twice the margin is halved instead.
SESSION_RENEWAL_MARGIN: Final = 1200

# TCP port of the HTTPS control channel of cameras, doorbells and camera hubs.
CAMERA_PORT: Final = 443

# TCP ports of the KLAP control channel, over plain HTTP and over HTTPS.
KLAP_PORT: Final = 80
KLAP_HTTPS_PORT: Final = 4433

# Usual ports of the control channels, which the identification of a device
# selects by itself. A connection on any other port goes through one the user
# chose, such as a port forwarded to the device: it is kept when the device is
# identified again, and the device knows nothing of it.
AUTOMATIC_PORTS: Final = frozenset({CAMERA_PORT, KLAP_PORT, KLAP_HTTPS_PORT})

# Highest TCP port number. A port a device announces above it cannot be
# reached, so the announcement offers no usable port.
HIGHEST_PORT: Final = 65535

# TCP port of the ONVIF service of cameras.
ONVIF_PORT: Final = 2020

# TCP port of the media service that carries recordings, live video and
# two-way audio.
MEDIA_PORT: Final = 8800

# Secret every firmware shares, the same on every device: it stands for the
# password in the key of the media a device announces without an account,
# and it is the password of one of the accounts built into the KLAP login.
FIRMWARE_SECRET: Final = "TPL075526460603"

# Codes by which the media service refuses a stream while it is busy with
# others: too many requests, too many clients, recording session occupied and
# recording sessions all in use.
MEDIA_BUSY_CODES: Final = frozenset({-52405, -52407, -52417, -52435})

# First login generation of the camera dialect whose firmware speaks the
# challenge and digest login, announced as text in the first request of that
# login. Below it, a camera is sent the MD5 form of the password, which can be
# replayed as it is.
SECURE_GENERATION: Final = 3

# Member of an answer that holds its error code.
KEY_ERROR_CODE: Final = "error_code"

# Method that carries several methods in one request.
METHOD_BATCH: Final = "multipleRequest"

# Most devices a hub is taken to pair, well above the 64 the largest hubs
# take. A list of paired devices that holds or announces more is no list of
# a hub: it is read no further and taken as incomplete. No more devices are
# adopted, nor kept from a pairing search, so that no answer can make the
# client keep any number of devices.
MAX_CHILDREN: Final = 256

# Type of the extra derivation through which a device of the TPAP login
# announces that it keeps a shadow form of the password.
SHADOW_TYPE: Final = "password_shadow"

# Method of every request that opens a session on the HTTPS port of a camera,
# which also names the login in the errors it raises.
METHOD_LOGIN: Final = "login"

# Headers by which the vendor application identifies itself to a camera, which
# some firmware insists on.
APP_HEADERS: Final = {
    "requestByApp": "true",
    "User-Agent": "Tapo CameraClient Android",
}

# Session no longer known to a device of the plug and chime family.
CODE_SESSION_TIMEOUT: Final = 9999

# Session token no longer accepted by a camera.
CODE_SESSION_EXPIRED: Final = -40401

# Nonce no longer accepted by a camera. The same code answers the first login
# request of a camera to hand out its challenge.
CODE_INVALID_NONCE: Final = -40413

# Login refused for lack of parameters: the firmware only accepts the SPAKE2+
# login scheme.
CODE_MISSING_PARAMS: Final = -40211

# General failure, which a camera also returns when the tag of a request does
# not match its session any more.
CODE_COMMON_FAILED: Final = -1

# Session token of the SPAKE2+ channel no longer accepted.
CODE_TOKEN_INVALID: Final = -40421

# Request the device could not parse. Seen for a whole batch, it means the
# device does not accept batches.
CODE_JSON_DECODE_FAILED: Final = -1003

# Device locked for a while after too many failed logins.
CODE_DEVICE_BLOCKED: Final = -40404

# Same request received twice within one second.
CODE_REPEATED_REQUEST: Final = -40109

# Device-side timeout, the only failure reported with a positive code by cameras.
CODE_DEVICE_TIMEOUT: Final = 40108

# Method the device does not know, in the SMART vocabulary.
CODE_UNKNOWN_METHOD: Final = -1002

# Unspecific failure, which a paired device also answers for a method it does
# not have.
CODE_UNSPECIFIC: Final = -1001

# Method the device does not support, in the camera vocabulary.
CODE_METHOD_NOT_SUPPORTED: Final = -40106

# Parameters the device does not accept, in the SMART vocabulary.
CODE_INVALID_PARAMS: Final = -1008

# Arguments the device does not accept, in the camera vocabulary.
CODE_INVALID_ARGUMENTS: Final = -40209

# Request in a format the device does not accept. A camera hub returns it,
# with either sign, for a SMART request relayed to a device that does not
# have the method.
CODE_PROTOCOL_FORMAT: Final = -40210

# Model of a paired device a camera hub cannot relay the request to.
CODE_CHILD_UNSUPPORTED: Final = -50021

# Failure of a paired device or of one of its methods, for this request only.
CODE_CHILD_FAILED: Final = -1301

# Too many failed logins on a TPAP device, which suspends them for a while.
CODE_ATTEMPTS_EXCEEDED: Final = -2101

# Credentials refused at the TPAP login.
CODE_TPAP_CREDENTIALS: Final = -2203

# Credentials the device does not know. In the answer to the handshake of
# the AES transport, it is how firmware that moved to the SPAKE2+ login turns
# that handshake down.
CODE_UNKNOWN_CREDENTIALS: Final = 1003

# Session of the TPAP channel no longer known to the device.
CODE_TPAP_SESSION: Final = -2402

# Pan and tilt motor busy with another move.
CODE_MOTOR_BUSY: Final = -64303

# Client-side code of a relay that brings no answer from the child, and of a
# media message whose error code is not an integer.
CODE_MISSING: Final = -100000

# Client-side code of a method the device left unanswered, or of a read it
# answered without the result object that holds the state.
CODE_NOT_QUERIED: Final = -100001

# Codes of a failure that a new session and another attempt can clear. Beyond
# the named ones: transport failed (1112) and transport not available (1002).
RETRYABLE_CODES: Final = frozenset(
    {
        CODE_SESSION_TIMEOUT,
        1112,
        1002,
        CODE_UNSPECIFIC,
        CODE_SESSION_EXPIRED,
        CODE_INVALID_NONCE,
        CODE_COMMON_FAILED,
        CODE_TOKEN_INVALID,
        CODE_PROTOCOL_FORMAT,
        CODE_TPAP_SESSION,
    }
)

# Codes of a method the device itself does not have, in the answer of that
# method.
METHOD_CODES: Final = frozenset({CODE_UNKNOWN_METHOD, CODE_METHOD_NOT_SUPPORTED})

# Codes of parameters the device itself refuses, in the answer of the method:
# the camera vocabulary also tells a format it does not accept that way.
INVALID_PARAMS_CODES: Final = frozenset(
    {CODE_INVALID_PARAMS, CODE_INVALID_ARGUMENTS, CODE_PROTOCOL_FORMAT}
)

# Codes of a method a paired device does not have, in the answer its hub
# relays: the unspecific failure a SMART device answers then, and the codes
# by which a camera hub refuses to relay a SMART request.
RELAY_METHOD_CODES: Final = METHOD_CODES | {
    CODE_UNSPECIFIC,
    CODE_CHILD_UNSUPPORTED,
    CODE_PROTOCOL_FORMAT,
    -CODE_PROTOCOL_FORMAT,
}

# Codes of parameters a paired device refuses, in the answer its hub relays.
RELAY_INVALID_PARAMS_CODES: Final = frozenset(
    {CODE_INVALID_PARAMS, CODE_INVALID_ARGUMENTS}
)

# Codes of a failure of one method, or of the paired device that should have
# answered it, that only concern this request: the next poll asks again.
FAILURE_CODES: Final = frozenset({CODE_CHILD_FAILED, CODE_DEVICE_TIMEOUT})

# Codes of a request sent again too soon, which is repeated once after a
# pause.
RATE_CODES: Final = frozenset({CODE_REPEATED_REQUEST})

# Codes a device usually returns for a method or a parameter it does not
# support, expected for single methods of a batch, with the unspecific error
# some devices answer for both.
UNSUPPORTED_CODES: Final = METHOD_CODES | INVALID_PARAMS_CODES | {CODE_UNSPECIFIC}

# Retryable codes that can only tell a lost session, wherever they are read at
# the top of an answer. The others are also what a device answers for a
# method it does not have, so they only count when nothing else was asked.
SESSION_CODES: Final = RETRYABLE_CODES - UNSUPPORTED_CODES

# Codes of refused credentials, for which another attempt is pointless and
# would count towards the lockout of the device: account not accepted (-1501),
# login failed (1111), handshake failed (1100), credentials unknown, request
# encrypted with the key of another account (-1005), HomeKit login failed
# (-40412) and the refusal of the TPAP login.
AUTH_CODES: Final = frozenset(
    {
        -1501,
        1111,
        1100,
        CODE_UNKNOWN_CREDENTIALS,
        -1005,
        -40412,
        CODE_TPAP_CREDENTIALS,
    }
)

# Codes by which a device tells that it suspended logins after too many
# failures, in the camera vocabulary and at the TPAP login, whether it
# answers them to a login or to a request of a session.
LOCKOUT_CODES: Final = frozenset({CODE_DEVICE_BLOCKED, CODE_ATTEMPTS_EXCEEDED})

# Codes of a user name the login of a camera does not accept, on firmware with
# the plain-hash login (-40411) and with the secure login (-60502).
USERNAME_CODES: Final = frozenset({-40411, -60502})
