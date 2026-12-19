"""Developer benchmark: actual Tk canvas, actual cached map, isolated state."""
import json
from pathlib import Path
import statistics
import time
import tkinter as tk
import cv2
from PIL import Image
from core import MapStore, DEFAULT_URL
from ballistics import load_height, load_weapons, terrain_reach
from mapview import MapViewport
from targets import TargetPlan
from ui import App


def make_benchmark_app():
    root=tk.Tk()
    root.withdraw()
    app=App.__new__(App)
    app.root=root
    app.canvas=tk.Canvas(root,width=1280,height=600)
    store=MapStore(Path(__file__).parent/'.cache')
    meta,ref=store.reference(DEFAULT_URL)
    app.reference=Image.fromarray(cv2.cvtColor(ref,cv2.COLOR_BGR2RGB))
    app.meta=meta
    app.viewport=MapViewport(1280,600,2300,2200,1.2)
    app.plan=TargetPlan(mortar=(2340,2340))
    app.plan.add((2700,2340))
    weapon=next(w for w in load_weapons(store) if w['name']=='Mortar')
    shell=weapon['shells'][0]
    app.terrain_range=terrain_reach(weapon,shell,load_height(store,meta),app.plan.mortar)
    app.minimum_range=shell.get('minDistance',0)
    app.solutions={1:{'bearing':90,'distance':360,'angle':'1450 密位'}}
    app.show_grid=tk.BooleanVar(value=True)
    app.show_range=tk.BooleanVar(value=True)
    app.show_region=tk.BooleanVar(value=False)
    app.last_region=None
    app.drag=None
    app._pan_render_after=None
    app.draw()
    return root,app


def run():
    root,app=make_benchmark_app()
    times=[]
    for _ in range(60):
        start=time.perf_counter()
        if hasattr(app,'pan_scene'):
            app.pan_scene(6,3)
        else:
            app.viewport.pan(6,3)
            app.draw()
        root.update_idletasks()
        times.append((time.perf_counter()-start)*1000)
    result={'median_ms':round(statistics.median(times),3),
            'p95_ms':round(sorted(times)[56],3),'frames':len(times)}
    root.destroy()
    print(json.dumps(result))


if __name__=='__main__': run()
