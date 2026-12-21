"""Display-only styling for the native meshes and the offscreen scene."""
from functools import lru_cache


_CLEAR_MASK = (255,) * 8 + (0,) * 248


@lru_cache(maxsize=1)
def _background(size):
    """Share the read-only studio backdrop between concurrent preview windows."""
    from PIL import Image
    height = size[1]
    ramp = Image.new('RGB', (1, height))
    ramp.putdata([tuple(round(a + (b-a)*y/max(1, height-1)) for a, b in
                        zip((37, 51, 72), (21, 32, 50))) for y in range(height)])
    return ramp.resize(size)


class PreviewFinish:
    def __init__(self, model):
        import numpy as np

        # Both generations pair each visible mesh with a collision mesh.
        # Leave collision colors, contact groups and all body transforms alone.
        for i, group in enumerate(model.geom_group):
            if group != 1:
                continue
            name = model.mesh(int(model.geom_dataid[i])).name
            if name.endswith(('_tip_sensor_frame', '_tip_link')):
                color = (.19, .48, .76)
            elif name.endswith(('_proximal_abd', '_link2')):
                color = (.23, .32, .44)
            else:
                color = (.78, .84, .90)
            model.geom_rgba[i, :3] = color
        vis = model.vis
        vis.quality.numslices = 48
        vis.quality.shadowsize = 1024
        vis.headlight.ambient[:] = (.28, .30, .32)
        vis.headlight.diffuse[:] = (.30, .30, .30)
        vis.headlight.specular[:] = (.14, .14, .14)

        # Keep fixtures entirely outside MjModel. Precompute inputs once per view.
        self.base = [(np.array([radius, height, 0.]), np.array([0., 0., z]),
                      np.array((*color, 1.), dtype=np.float32))
                     for z, height, radius, color in (
                         (-.006, .006, .071, (.19, .27, .38)),
                         (-.013, .001, .070, (.19, .58, .82)),
                         (-.017, .003, .075, (.105, .165, .245)))]
        self.identity = np.eye(3).ravel()

    def decorate(self, mj, scene):
        for size, pos, rgba in self.base:
            if scene.ngeom >= scene.maxgeom:
                break
            geom = scene.geoms[scene.ngeom]
            mj.mjv_initGeom(geom, mj.mjtGeom.mjGEOM_CYLINDER, size, pos, self.identity, rgba)
            scene.ngeom += 1
        for direction, color, shadow in (
                ((.63, .42, -.65), (.65, .62, .56), True),
                ((-.55, -.50, -.67), (.31, .42, .56), False)):
            if scene.nlight >= len(scene.lights):
                break
            light = scene.lights[scene.nlight]
            light.type = mj.mjtLightType.mjLIGHT_DIRECTIONAL
            light.dir[:] = direction
            light.pos[:] = [-.35*x for x in direction]
            light.diffuse[:] = color
            light.specular[:] = (.22, .22, .22)
            light.castshadow = shadow
            scene.nlight += 1

    def backdrop(self, image, *, fast=False):
        # Keep multisampling on the hand. A binary clear-color mask avoids a
        # second full-frame alpha blend for the high-rate glove target.
        blue = image.getchannel('B')
        mask = (blue.point(_CLEAR_MASK, mode='1') if fast
                else blue.point(lambda b: 255 - 16*b))
        image.paste(_background(image.size), mask=mask)
