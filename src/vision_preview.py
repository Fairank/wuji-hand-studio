"""A display-only renderer. Never block the camera deadman on model loading or GL."""
import base64
import io
import threading
import time


class CameraPreview:
    def __init__(self):
        self.lock=threading.Lock()
        self.wake=threading.Event()
        self.latest=None
        self.closed=False
        self.images={}
        self.error=''
        self.thread=threading.Thread(target=self._run,daemon=True,name='camera-preview')
        self.thread.start()

    def offer(self,epoch,hands):
        with self.lock:
            self.latest=(epoch,{h['side']:h['q'] for h in hands if h['q'] is not None})
            self.wake.set()

    def image(self,epoch,side):
        with self.lock:
            found=self.images.get(side)
            return found[2] if found and found[0]==epoch and time.monotonic()-found[1]<.45 else ''

    def close(self):
        with self.lock:
            self.closed=True
            self.latest=None
            self.wake.set()

    def _run(self):
        views={}
        try:
            import mujoco as mj
            from PIL import Image
            from device_profiles import load_native_model
            from pose_view import _prepare_display, _RENDERER_LIFECYCLE_LOCK
            from view_camera import DEFAULT
            option=mj.MjvOption()
            option.geomgroup[0]=option.geomgroup[2]=0
            option.sitegroup[:]=0
            camera=mj.MjvCamera()
            camera.lookat[:]=DEFAULT['lookat']
            camera.lookat[2]-=.048
            camera.distance=DEFAULT['distance']
            camera.azimuth=DEFAULT['azimuth']
            camera.elevation=DEFAULT['elevation']
            while self.wake.wait():
                with self.lock:
                    if self.closed:return
                    epoch,poses=self.latest
                    self.wake.clear()
                for side,q in poses.items():
                    if side not in views:
                        key='hand2_'+side
                        m=load_native_model(key)
                        finish=_prepare_display(m,key)
                        with _RENDERER_LIFECYCLE_LOCK:
                            renderer=mj.Renderer(m,height=336,width=456)
                        views[side]=(m,mj.MjData(m),renderer,finish)
                        # Cold GL setup may take seconds. Never label the input
                        # that initiated model loading as the latest sample.
                        continue
                    m,d,renderer,finish=views[side]
                    for jid,x in zip(m.actuator_trnid[:,0],q):
                        d.qpos[m.jnt_qposadr[jid]]=x
                    mj.mj_forward(m,d)
                    renderer.update_scene(d,camera=camera,scene_option=option)
                    if finish:finish.decorate(mj,renderer.scene)
                    image=Image.fromarray(renderer.render())
                    if finish:finish.backdrop(image,fast=True)
                    output=io.BytesIO()
                    image.save(output,format='JPEG',quality=83)
                    with self.lock:
                        self.images[side]=(epoch,time.monotonic(),base64.b64encode(output.getvalue()).decode())
        except Exception:
            self.error='3D 预览不可用，请检查图形环境 / 3D preview unavailable'
        finally:
            for _,_,renderer,_ in views.values():
                with _RENDERER_LIFECYCLE_LOCK:renderer.close()
