"""Constants of the Tapo / Kasa client.

Ports, time limits and device error codes shared by the modules of the
client. This module imports nothing from the package, so every other module
can rely on it.

The error codes are the integers a device returns in the error_code member of
its answers. Only the codes the client reacts to are named here; any other
code is reported to the caller as it is.
"""

from typing import Final

# Time limit in seconds of one HTTP exchange, covering the connection, the TLS
# negotiation, the request and the complete answer.
DEFAULT_TIMEOUT: Final = 10.0

# Attempts added to the first one when a query fails in a way worth retrying.
DEFAULT_RETRIES: Final = 3

# Pause in seconds before a retry that needs a new session, which gives the
# device time to drop the previous one.
RETRY_PAUSE: Final = 1.0

# TCP port of the HTTPS control channel of cameras, doorbells and camera hubs.
CAMERA_PORT: Final = 443

# TCP ports of the KLAP control channel, over plain HTTP and over HTTPS.
KLAP_PORT: Final = 80
KLAP_HTTPS_PORT: Final = 4433

# TCP port of the ONVIF service of cameras.
ONVIF_PORT: Final = 2020

# TCP port of the media service that carries recordings, live video and
# two-way audio.
MEDIA_PORT: Final = 8800

# First login generation of the camera dialect whose firmware speaks the
# challenge and digest login, announced as text in the first request of that
# login. Below it, a camera is sent the MD5 form of the password, which can be
# replayed as it is.
SECURE_GENERATION: Final = 3

# Member of an answer that holds its error code.
KEY_ERROR_CODE: Final = "error_code"

# Method that carries several methods in one request.
METHOD_BATCH: Final = "multipleRequest"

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

# Pan and tilt motor busy with another move.
CODE_MOTOR_BUSY: Final = -64303

# Client-side code of an answer that carries no integer error code.
CODE_MISSING: Final = -100000

# Client-side code of a method the device left unanswered.
CODE_NOT_QUERIED: Final = -100001

# Codes of a failure that a new session and another attempt can clear. Beyond
# the named ones: transport failed (1112), transport not available (1002),
# unspecific error (-1001) and protocol format error (-40210).
RETRYABLE_CODES: Final = frozenset(
    {
        CODE_SESSION_TIMEOUT,
        1112,
        1002,
        -1001,
        CODE_SESSION_EXPIRED,
        CODE_INVALID_NONCE,
        CODE_COMMON_FAILED,
        CODE_TOKEN_INVALID,
        -40210,
    }
)

# Codes a device usually returns for a method or a parameter it does not
# support, expected for single methods of a batch: wrong parameters (-1008),
# unknown method (-1002), unspecific error (-1001), method not supported
# (-40106) and protocol format error (-40210).
UNSUPPORTED_CODES: Final = frozenset({-1008, -1002, -1001, -40106, -40210})

# Retryable codes that can only tell a lost session, wherever they are read at
# the top of an answer. The others are also what a device answers for a
# method it does not have, so they only count when nothing else was asked.
SESSION_CODES: Final = RETRYABLE_CODES - UNSUPPORTED_CODES

# Codes of refused credentials, for which another attempt is pointless and
# would count towards the lockout of the device: account not accepted (-1501),
# login failed (1111), handshake failed (1100), credentials unknown (1003),
# request encrypted with the key of another account (-1005) and HomeKit login
# failed (-40412).
AUTH_CODES: Final = frozenset({-1501, 1111, 1100, 1003, -1005, -40412})

# Codes of a user name the login of a camera does not accept, on firmware with
# the plain-hash login (-40411) and with the secure login (-60502).
USERNAME_CODES: Final = frozenset({-40411, -60502})
