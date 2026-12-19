"""Compare actual Tk zoom frame cost using the cached 4096px Tallil map."""
import json
import statistics
import time
from bench_pan import make_benchmark_app


def run():
    root,app=make_benchmark_app()
    samples=[]
    for i in range(30):
        start=time.perf_counter()
        app.zoom(1.2 if i%2==0 else 1/1.2,800,260)
        if hasattr(app,'flush_zoom_frame'):
            if app._zoom_frame_after is not None:
                root.after_cancel(app._zoom_frame_after)
                app._zoom_frame_after=None
            app.flush_zoom_frame()
        root.update_idletasks()
        samples.append((time.perf_counter()-start)*1000)
    result={'median_frame_ms':round(statistics.median(samples),3),
            'p95_frame_ms':round(sorted(samples)[27],3),'frames':len(samples)}
    if hasattr(app,'cancel_zoom_render'):
        app.cancel_zoom_render()
    root.destroy()
    print(json.dumps(result))


if __name__=='__main__': run()
