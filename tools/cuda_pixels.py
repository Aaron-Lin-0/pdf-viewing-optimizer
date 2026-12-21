"""Optional CUDA pixel conversion for research; requires the NVIDIA driver and NVRTC."""
import ctypes as c
import glob
import os
from time import perf_counter

_KERNEL = r'''extern "C" __global__ void pixels(const unsigned char *src, unsigned char *rgb,
    unsigned char *gray, unsigned int *color, unsigned int width,
    unsigned int stride, unsigned int count) {
  int colored = 0;
  for (unsigned long long i = (unsigned long long)blockIdx.x * blockDim.x + threadIdx.x; i < count;
       i += (unsigned long long)blockDim.x * gridDim.x) {
    unsigned int p = (i / width) * stride + (i % width) * 3;
    unsigned char b = src[p], g = src[p+1], r = src[p+2];
    rgb[3*i] = r; rgb[3*i+1] = g; rgb[3*i+2] = b;
    gray[i] = b;
    colored |= b != g || g != r;
  }
  if (__syncthreads_or(colored) && threadIdx.x == 0) atomicOr(color, 1u);
}'''


def _bind(lib, name, args):
    fn = getattr(lib, name)
    fn.argtypes = args
    fn.restype = c.c_int
    return fn


class CudaPixels:
    """Convert PDFium BGR bitmaps on device. Instances are not thread-safe."""
    def __init__(self):
        self.last = {}
        self._context = c.c_void_p()
        self._module = c.c_void_p()
        self._buffers = {}
        self._dll_dir = None
        self._closed = False
        try:
            root = os.environ.get('CUDA_PATH', '')
            if not os.path.isabs(root):
                raise RuntimeError('Set CUDA_PATH to the absolute CUDA toolkit directory.')
            directory = os.path.join(root, 'bin', 'x64')
            candidates = sorted(p for p in glob.glob(os.path.join(directory, 'nvrtc64_*.dll'))
                                if 'builtins' not in p and '.alt.' not in p)
            if not candidates:
                raise RuntimeError('NVRTC not found under CUDA_PATH/bin/x64')
            self._dll_dir = os.add_dll_directory(directory)
            self._nv = c.WinDLL(candidates[-1])
            self._cu = c.WinDLL('nvcuda.dll', winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
            self._setup()
        except BaseException:
            self.close()
            raise

    def _setup(self):
        v, u, z, p = c.c_void_p, c.c_uint, c.c_size_t, c.POINTER
        cu = self._cu
        signatures = {
            'cuInit': [u], 'cuDeviceGet': [p(c.c_int), c.c_int],
            'cuCtxCreate_v2': [p(v), u, c.c_int], 'cuCtxSetCurrent': [v],
            'cuCtxDestroy_v2': [v], 'cuModuleLoadData': [p(v), v],
            'cuModuleUnload': [v], 'cuModuleGetFunction': [p(v), v, c.c_char_p],
            'cuMemAlloc_v2': [p(c.c_uint64), z], 'cuMemFree_v2': [c.c_uint64],
            'cuMemcpyHtoD_v2': [c.c_uint64, v, z],
            'cuMemcpyDtoH_v2': [v, c.c_uint64, z],
            'cuMemsetD32_v2': [c.c_uint64, u, z],
            'cuLaunchKernel': [v, u, u, u, u, u, u, u, v, p(v), p(v)],
            'cuCtxSynchronize': [],
        }
        for name, args in signatures.items():
            _bind(cu, name, args)
        nv = self._nv
        for name, args in {
            'nvrtcCreateProgram': [p(v), c.c_char_p, c.c_char_p, c.c_int, p(c.c_char_p), p(c.c_char_p)],
            'nvrtcCompileProgram': [v, c.c_int, p(c.c_char_p)],
            'nvrtcGetProgramLogSize': [v, p(z)], 'nvrtcGetProgramLog': [v, c.c_char_p],
            'nvrtcGetPTXSize': [v, p(z)], 'nvrtcGetPTX': [v, c.c_char_p],
            'nvrtcDestroyProgram': [p(v)],
        }.items():
            _bind(nv, name, args)
        self._check(cu.cuInit(0), 'cuInit')
        device = c.c_int()
        self._check(cu.cuDeviceGet(c.byref(device), 0), 'cuDeviceGet')
        self._check(cu.cuCtxCreate_v2(c.byref(self._context), 0, device), 'cuCtxCreate')
        program = v()
        self._check(nv.nvrtcCreateProgram(c.byref(program), _KERNEL.encode(), b'pixels.cu', 0, None, None), 'nvrtcCreateProgram')
        try:
            options = (c.c_char_p * 1)(b'--gpu-architecture=compute_75')
            result = nv.nvrtcCompileProgram(program, 1, options)
            if result:
                size = z()
                nv.nvrtcGetProgramLogSize(program, c.byref(size))
                log = c.create_string_buffer(max(1, size.value))
                nv.nvrtcGetProgramLog(program, log)
                raise RuntimeError('NVRTC compilation failed: ' + log.value.decode(errors='replace'))
            size = z()
            self._check(nv.nvrtcGetPTXSize(program, c.byref(size)), 'nvrtcGetPTXSize')
            ptx = c.create_string_buffer(size.value)
            self._check(nv.nvrtcGetPTX(program, ptx), 'nvrtcGetPTX')
            self._check(cu.cuModuleLoadData(c.byref(self._module), ptx), 'cuModuleLoadData')
        finally:
            nv.nvrtcDestroyProgram(c.byref(program))
        self._function = v()
        self._check(cu.cuModuleGetFunction(c.byref(self._function), self._module, b'pixels'), 'cuModuleGetFunction')

    @staticmethod
    def _check(code, operation):
        if code:
            raise RuntimeError(f'{operation} failed with CUDA status {code}')

    def _buffer(self, name, size):
        old = self._buffers.get(name)
        if old and old[1] >= size:
            return old[0]
        ptr = c.c_uint64()
        self._check(self._cu.cuMemAlloc_v2(c.byref(ptr), size), 'cuMemAlloc')
        self._buffers[name] = (ptr, size)
        if old:
            self._check(self._cu.cuMemFree_v2(old[0]), 'cuMemFree')
        return ptr

    def convert(self, bitmap, blocks=100, *, threads=256):
        if self._closed:
            raise RuntimeError('CUDA converter is closed')
        if type(blocks) is not int or not 1 <= blocks <= 65535 or type(threads) is not int or not 1 <= threads <= 1024:
            raise ValueError('Invalid CUDA launch dimensions')
        width, height, stride = bitmap.width, bitmap.height, bitmap.stride
        if (not all(isinstance(x, int) and not isinstance(x, bool) for x in (width, height, stride))
                or width <= 0 or height <= 0 or width * height > 40_000_000
                or stride < width * 3 or stride * height > 0xffffffff
                or bitmap.format != 2 or bitmap.rev_byteorder):
            raise ValueError('Unsupported or invalid BGR bitmap')
        buf = bitmap.buffer
        if not isinstance(buf, c.Array) or c.sizeof(buf) < stride * (height - 1) + width * 3:
            raise ValueError('Bitmap buffer is too small or not a ctypes array')
        count = width * height
        span = stride * (height - 1) + width * 3
        cu = self._cu
        self.last = {}
        self._check(cu.cuCtxSetCurrent(self._context), 'cuCtxSetCurrent')
        src = self._buffer('source', span)
        rgb = self._buffer('rgb', count * 3)
        gray = self._buffer('gray', count)
        flag = self._buffer('flag', 4)
        t = perf_counter()
        self._check(cu.cuMemcpyHtoD_v2(src, c.addressof(buf), span), 'cuMemcpyHtoD')
        self._check(cu.cuMemsetD32_v2(flag, 0, 1), 'cuMemsetD32')
        self.last['upload'] = perf_counter() - t
        w, s, n = c.c_uint(width), c.c_uint(stride), c.c_uint(count)
        args = (c.c_void_p * 7)(*[c.cast(c.byref(x), c.c_void_p) for x in (src, rgb, gray, flag, w, s, n)])
        t = perf_counter()
        self._check(cu.cuLaunchKernel(self._function, blocks, 1, 1, threads, 1, 1, 0, None, args, None), 'cuLaunchKernel')
        self._check(cu.cuCtxSynchronize(), 'cuCtxSynchronize')
        self.last['kernel'] = perf_counter() - t
        t = perf_counter()
        color = c.c_uint()
        self._check(cu.cuMemcpyDtoH_v2(c.byref(color), flag, 4), 'cuMemcpyDtoH flag')
        size = count * (3 if color.value else 1)
        result = (c.c_ubyte * size)()
        self._check(cu.cuMemcpyDtoH_v2(result, rgb if color.value else gray, size), 'cuMemcpyDtoH pixels')
        raw = bytes(result)
        self.last['download'] = perf_counter() - t
        return raw, 'RGB' if color.value else 'L'

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._context and hasattr(self, '_cu'):
            self._cu.cuCtxSetCurrent(self._context)
            for ptr, _ in self._buffers.values():
                self._cu.cuMemFree_v2(ptr)
            self._buffers.clear()
            if self._module:
                self._cu.cuModuleUnload(self._module)
            self._cu.cuCtxDestroy_v2(self._context)
            self._context = c.c_void_p()
        if self._dll_dir:
            self._dll_dir.close()
            self._dll_dir = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
