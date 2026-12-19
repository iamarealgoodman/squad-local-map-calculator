"""Pre-filtered image pyramid for responsive interactive map zooming."""
from PIL import Image
import cv2
import numpy as np


class RasterPyramid:
    def __init__(self, source):
        self.source=source
        self.levels=[source]
        self._fast_level=None
        self._fast_array=None
        image=source
        while max(image.size)>256:
            size=(max(1,(image.width+1)//2),max(1,(image.height+1)//2))
            image=image.resize(size,Image.Resampling.BOX)
            self.levels.append(image)

    def level_for(self, size, box):
        x0,y0,x1,y1=box
        desired=max(size[0]/(x1-x0),size[1]/(y1-y0))
        chosen=self.source
        for image in self.levels[1:]:
            factor=min(image.width/self.source.width,image.height/self.source.height)
            if factor<desired:
                break
            chosen=image
        return chosen

    def render(self, box, size, fast=False):
        image=self.level_for(size,box)
        fx,fy=image.width/self.source.width,image.height/self.source.height
        sample=(box[0]*fx,box[1]*fy,box[2]*fx,box[3]*fy)
        if fast:
            if self._fast_level is not image:
                self._fast_level=image
                self._fast_array=np.asarray(image)
            sx,sy=(sample[2]-sample[0])/size[0],(sample[3]-sample[1])/size[1]
            matrix=np.float32([[sx,0,sample[0]+sx*.5-.5],[0,sy,sample[1]+sy*.5-.5]])
            pixels=cv2.warpAffine(self._fast_array,matrix,size,
                                 flags=cv2.INTER_LINEAR|cv2.WARP_INVERSE_MAP,
                                 borderMode=cv2.BORDER_REPLICATE)
            return Image.fromarray(pixels)
        return image.resize(size,Image.Resampling.LANCZOS,box=sample)
