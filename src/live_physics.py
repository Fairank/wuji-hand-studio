"""Isolated Hand 2 beta2 spring-key simulation. No device or SDK interfaces."""
import base64
import io
import math
from pathlib import Path
from xml.etree import ElementTree as ET

import mujoco as mj
import numpy as np
from PIL import Image


def _vector(values):
    return ' '.join(f'{x:.9g}' for x in values)


def _scene(side):
    if side not in ('left', 'right'):
        raise ValueError('Unknown hand side')
    path = Path(__file__).resolve().parent / 'assets' / 'hand2' / 'mjcf' / (side + '.xml')
    root = ET.parse(path).getroot()
    compiler = root.find('compiler')
    compiler.set('meshdir', (path.parent / compiler.get('meshdir')).resolve().as_posix())
    world = root.find('worldbody')
    sign = 1 if side == 'right' else -1

    # Keep the original robot's collision geoms, dynamics and actuators. Only
    # the visual meshes receive new finishes. Group 2 is hidden at draw time.
    for geom in world.iter('geom'):
        if geom.get('group') != '1':
            continue
        mesh = geom.get('mesh', '')
        color = '.78 .84 .9 1'
        if mesh.endswith('_tip_sensor_frame'):
            color = '.19 .48 .76 1'
        elif mesh.endswith('_proximal_abd'):
            color = '.23 .32 .44 1'
        geom.set('rgba', color)
    visual = ET.SubElement(root, 'visual')
    ET.SubElement(visual, 'global', offwidth='640', offheight='480', fovy='36')
    ET.SubElement(visual, 'quality', offsamples='4', shadowsize='1536', numslices='48', numstacks='24')
    ET.SubElement(visual, 'headlight', ambient='.28 .3 .32', diffuse='.3 .3 .3',
                  specular='.14 .14 .14')
    ET.SubElement(root.find('asset'), 'texture', type='skybox', builtin='gradient',
                  rgb1='.025 .05 .11', rgb2='.24 .32 .42', width='256', height='256')
    for x, y, intensity, shadow in ((-.29, .19, '.65 .62 .56', 'true'), (.24, -.22, '.31 .42 .56', 'false')):
        pos = np.array([x, sign*y, -.36])
        ET.SubElement(world, 'light', pos=_vector(pos), dir=_vector([0, 0, -.09] - pos),
                      type='directional', diffuse=intensity, specular='.22 .22 .22', castshadow=shadow)

    # These fixed fixture coordinates are in the bundled model's wrist frame.
    # The axis follows the tangent of the index tip around mid-stroke.
    origin = np.array([.03429, sign*.0214, -.16585])
    axis = np.array([-.130, sign*.962, .240])
    axis /= np.linalg.norm(axis)
    key = ET.SubElement(world, 'body', name='spring_key', pos=_vector(origin))
    ET.SubElement(key, 'joint', type='slide', name='travel', axis=_vector(axis), range='0 .035',
                  damping='.75', stiffness='36', armature='.0002', limited='true')
    ET.SubElement(key, 'geom', name='cap', type='sphere', size='.009', mass='.004',
                  rgba='1 .41 .055 1', friction='.6 .002 .0001', solref='.006 1')

    def tube(parent, a, b, radius, color):
        start = origin if parent is world else np.zeros(3)
        ET.SubElement(parent, 'geom', type='cylinder', size=str(radius), rgba=color,
                      fromto=_vector(np.r_[start + a*axis, start + b*axis]),
                      density='0', contype='0', conaffinity='0')

    tube(key, .006, .039, .0024, '.31 .43 .58 1')
    tube(key, .0065, .008, .0069, '.98 .54 .13 1')
    tube(world, .035, .053, .007, '.2 .31 .44 1')
    tube(world, .034, .037, .0078, '.85 .9 .97 1')
    tube(world, .05, .054, .01, '.24 .38 .53 1')
    tube(world, .048, .050, .0078, '1 .48 .13 1')
    for z, height, radius, color in ((.006, .006, .071, '.19 .27 .38'),
                                      (.013, .001, .07, '.19 .58 .82'),
                                      (.017, .003, .075, '.105 .165 .245')):
        ET.SubElement(world, 'geom', type='cylinder', pos=f'0 0 {z}', size=f'{radius} {height}',
                      rgba=color + ' 1', contype='0', conaffinity='0')
    return mj.MjModel.from_xml_string(ET.tostring(root, encoding='unicode'))


class LivePhysics:
    """One owner thread per instance, with a persistent offscreen context."""

    def __init__(self, side):
        model = self.model = _scene(side)
        self.data = mj.MjData(model)
        prefix = side[0] + '_'
        self.stroke = np.zeros(model.nu)
        for digit, values in (('FF', (.25, 0, .28, .16)), ('MF', (.04, 0, .07, .03)),
                              ('RF', (.06, 0, .09, .04)), ('LF', (.08, 0, .12, .05))):
            for i, value in enumerate(values):
                self.stroke[model.actuator(prefix + digit + 'J' + str(i)).id] = value
        self.joints = model.jnt_qposadr[model.actuator_trnid[:, 0]]
        self.slider = model.joint('travel').qposadr[0]
        self.cap = model.geom('cap').id
        self.tip = {model.body(prefix + 'index_finger_' + part).id for part in ('distal', 'tip_sensor_frame')}
        self.options = mj.MjvOption()
        self.options.geomgroup[2] = 0
        self.options.sitegroup[:] = 0
        self.camera = mj.MjvCamera()
        self.camera.lookat[:] = [.012, .01 if side == 'right' else -.01, -.069]
        self.heading = -43 if side == 'right' else 43
        self.axis = model.joint('travel').axis
        radial = np.cross(self.axis, [0, 0, 1])
        radial /= np.linalg.norm(radial)
        self.turns = np.linspace(0, 1, 61)[:, None]
        angle = self.turns * 10 * math.pi
        self.coil = .0051 * (radial * np.cos(angle) + np.cross(self.axis, radial) * np.sin(angle))
        self.amount = self.remainder = 0.
        mj.mj_forward(model, self.data)
        self.renderer = mj.Renderer(model, width=640, height=480, max_geom=256)

    def _advance(self, dt, mode, amount):
        if mode == 'paused':
            return
        model, data = self.model, self.data
        step = model.opt.timestep
        total = self.remainder + dt
        count = math.floor(total / step + 1e-9)
        self.remainder = max(0., total - count * step)
        if mode == 'manual':
            self.amount = float(amount)
            data.ctrl[:] = self.stroke * self.amount
        for _ in range(count):
            if mode == 'auto':
                self.amount = .5 - .5 * math.cos(math.pi * (data.time + step))
                data.ctrl[:] = self.stroke * self.amount
            mj.mj_step(model, data)
        if count:
            # Recompute contacts and mesh transforms at the reported state.
            mj.mj_forward(model, data)

    def _touching(self):
        for contact in self.data.contact:
            if self.cap in (contact.geom1, contact.geom2):
                other = contact.geom2 if contact.geom1 == self.cap else contact.geom1
                if self.model.geom_bodyid[other] in self.tip and contact.dist <= 0:
                    return True
        return False

    def _render(self, azimuth, elevation, zoom):
        self.camera.azimuth = self.heading + azimuth
        self.camera.elevation = 10 + elevation
        self.camera.distance = .415 / zoom
        self.renderer.update_scene(self.data, camera=self.camera, scene_option=self.options)
        # Both bundled models point along -Z. Roll only the viewing cameras,
        # leaving gravity, the wrist frame and all physical geometry untouched.
        for camera in self.renderer.scene.camera:
            camera.up[:] *= -1
        # Draw the exposed spring at its measured length. Decorative turns
        # belong only to the renderer, never to the model or its contact set.
        scene = self.renderer.scene
        length = max(0., .026 - self.data.qpos[self.slider])
        points = self.data.geom_xpos[self.cap] + self.coil + self.axis * (.008 + self.turns * length)
        color = np.array([.78, .85, .94, 1.], dtype=np.float32)
        zero, identity = np.zeros(3), np.eye(3).ravel()
        for start, end in zip(points, points[1:]):
            wire = scene.geoms[scene.ngeom]
            mj.mjv_initGeom(wire, mj.mjtGeom.mjGEOM_CAPSULE, zero, zero, identity, color)
            mj.mjv_connector(wire, mj.mjtGeom.mjGEOM_CAPSULE, .00068, start, end)
            scene.ngeom += 1
        pixels = self.renderer.render()
        stream = io.BytesIO()
        Image.fromarray(pixels).save(stream, 'JPEG', quality=88)
        return base64.b64encode(stream.getvalue()).decode('ascii')

    def frame(self, dt, mode, amount, azimuth, elevation, zoom, reset=False):
        if self.renderer is None:
            raise RuntimeError('Simulation is closed')
        if mode not in ('auto', 'manual', 'paused') or type(reset) is not bool:
            raise ValueError('Invalid simulation mode')
        for value, low, high in ((dt, 0, .1), (amount, 0, 1), (azimuth, -180, 180),
                                 (elevation, -50, 50), (zoom, .7, 1.6)):
            if type(value) not in (int, float) or not low <= value <= high:
                raise ValueError('Invalid simulation control')
        if reset:
            mj.mj_resetData(self.model, self.data)
            self.amount = self.remainder = 0.
            mj.mj_forward(self.model, self.data)
        else:
            self._advance(dt, mode, amount)
        return dict(jpeg=self._render(azimuth, elevation, zoom), time=float(self.data.time),
                    amount=self.amount, travel=max(0., float(self.data.qpos[self.slider]) * 1000),
                    contact=self._touching(), target=self.data.ctrl.tolist(),
                    position=self.data.qpos[self.joints].tolist())

    def close(self):
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None
