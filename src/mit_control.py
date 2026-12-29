"""Configure the already selected Hand 2 mode on the owning control thread.

The owner verifies identity, disabled state, all 20 joints and fresh feedback.
This module never selects a mode, enables a hand, retries or changes current_scale.
"""
import struct

from capture import canonical_motion_mode, read_hand_mode


# WUJI's MIT sweep uses per-joint limits of 0.08–0.25 N·m. Use the lowest
# example value across all joints for this workbench's initial demonstrations.
# https://docs.wuji.tech/zh/wuji-hand2/v2.2/sdk-practice/mit-sweep
# https://docs.wuji.tech/zh/wuji-hand2/v2.3/sdk-practice/mit-sweep
TORQUE_LIMIT_NM = .08
_FLOAT32_MAX = float.fromhex('0x1.fffffep+127')


class _ControlRejected(ValueError):
    """A validly received configuration or acknowledgement cannot be used."""


def _float32(value):
    return struct.unpack('f', struct.pack('f', value))[0]


def _number(value):
    return type(value) in (int, float) and 0 <= value <= _FLOAT32_MAX and (not value or _float32(value) > 0)


def motion_settings(mode, *, current_limit_A=None, legacy_gains=None):
    """Return a fresh mode-specific profile. Never translate between A and N·m."""
    mode = canonical_motion_mode(mode)
    if mode == 'MitV2':
        if current_limit_A is not None or legacy_gains is not None:
            raise ValueError('MIT_V2 不可混用旧版电流或增益 / Do not mix MIT and MIT_V2 settings')
        from parameter_file import mit_v2_gains
        import motion_parameters
        kp,kd=mit_v2_gains(vars(motion_parameters))
        return dict(control_mode=mode, effort_unit='N·m', torque_limit_Nm=TORQUE_LIMIT_NM,
                    kp=kp, kd=kd)
    if mode != 'Mit':
        raise ValueError('仅支持已确认的 MIT 或 MIT_V2 / Verify the active MIT or MIT_V2 mode')
    from motion_parameters import CURRENT_LIMIT_A, KP, KD
    limit = CURRENT_LIMIT_A if current_limit_A is None else current_limit_A
    gains = (KP, KD) if legacy_gains is None else legacy_gains
    if (not _number(limit) or limit > 2 or type(gains) not in (tuple, list)
            or len(gains) != 2 or not all(_number(v) for v in gains)):
        raise ValueError('MIT 电流或增益无效 / Invalid MIT current limit or gains')
    return dict(control_mode=mode, effort_unit='A', current_limit_A=float(limit),
                kp=float(gains[0]), kd=float(gains[1]))


def _validated_settings(profile):
    if not isinstance(profile, dict):
        raise ValueError('MIT 配置缺失 / Missing MIT configuration')
    if any(key in profile for key in ('MIT_V2_KP','MIT_V2_KD','mit_v2_kp','mit_v2_kd','KP','KD')):
        raise ValueError('不可混用不同模式的增益 / Conflicting gain fields')
    mode = profile.get('control_mode')
    if type(mode) is str and mode == 'MitV2' and 'current_limit_A' not in profile:
        expected = motion_settings(mode)
    elif type(mode) is str and mode == 'Mit' and 'torque_limit_Nm' not in profile:
        expected = motion_settings(mode, current_limit_A=profile.get('current_limit_A'),
                                   legacy_gains=(profile.get('kp'), profile.get('kd')))
    else:
        raise ValueError('MIT 模式与限幅单位不一致 / Conflicting MIT mode and limit')
    for key, value in expected.items():
        actual = profile.get(key)
        valid_type = type(actual) is str if type(value) is str else _number(actual)
        if not valid_type or actual != value:
            raise ValueError('MIT 配置不完整或不匹配 / Invalid MIT configuration: ' + key)
    return expected


def _matches(value, expected):
    # Reject even a one-step clipped value. The SDK exposes float32 through Python floats.
    return _number(value) and value in (expected, _float32(expected))


def configure_control(hand, profile):
    """Use synchronous SDK writes and verify every return before the owner enables."""
    settings = _validated_settings(profile)
    mode = settings['control_mode']
    torque = mode == 'MitV2'
    limit = settings['torque_limit_Nm' if torque else 'current_limit_A']
    kp, kd = settings['kp'], settings['kd']

    def verify_mode():
        if canonical_motion_mode(read_hand_mode(hand)) != mode:
            raise _ControlRejected('MIT 控制模式已变化或不可核对 / MIT control mode changed or unavailable')

    try:
        effort, gains = hand.effort_limit(), hand.mit_params()
        if not all(callable(getattr(r, method, None)) for r in (effort, gains) for method in ('get', 'set')):
            raise _ControlRejected('MIT 参数接口不可用 / MIT configuration API unavailable')
        if torque:
            verify_mode()
            prior = effort.get()
            if type(prior) is not list or len(prior) != 20 or not all(_number(v) for v in prior):
                raise _ControlRejected('MIT_V2 原力矩上限读回不完整 / Incomplete existing torque limits')
            if min(prior) < _float32(limit):
                raise _ControlRejected('MIT_V2 已有更低的力矩上限，未写入 / Existing torque limit is lower')
        verify_mode()
        if effort.set(limit) is not None:
            raise _ControlRejected('MIT 限幅写入未确认 / MIT limit write unconfirmed')
        verify_mode()
        if gains.set((kp, kd)) is not None:
            raise _ControlRejected('MIT 增益写入未确认 / MIT gain write unconfirmed')
        actual_gains = gains.get()
        if (type(actual_gains) is not list or len(actual_gains) != 20 or
                any(not _matches(getattr(p, 'kp', None), kp) or not _matches(getattr(p, 'kd', None), kd)
                    for p in actual_gains)):
            raise _ControlRejected('MIT 控制增益读回不符 / MIT gain readback mismatch')
        actual_limits = effort.get()
        if (type(actual_limits) is not list or len(actual_limits) != 20 or
                any(not _matches(v, limit) for v in actual_limits)):
            raise _ControlRejected('MIT 限幅读回不符 / MIT limit readback mismatch')
        verify_mode()
    except _ControlRejected:
        raise
    except Exception as error:
        raise ValueError('MIT 参数通信失败 / MIT parameter exchange failed: ' + str(error)) from error
