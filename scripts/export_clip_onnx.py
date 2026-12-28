"""Export the two weight-free QuickGELU graphs using an offline development environment."""

import hashlib
import json
import struct
import sys
import tempfile
from argparse import ArgumentParser
from pathlib import Path

import numpy as np
import onnx
import open_clip
import torch
from onnx import helper, numpy_helper

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core.pose.clip_weights import CLIP_FILE, CLIP_SHA256, find_weights


class TextEncoder(torch.nn.Module):
    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, tokens):
        return self.model.encode_text(tokens)


def weight_index(path):
    # External offsets refer to the original safetensors file, including its header.
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != CLIP_SHA256:
            raise ValueError('Expected the pinned ViT-B-32-quickgelu OpenAI weights')
        f.seek(0)
        size = struct.unpack('<Q', f.read(8))[0]
        header = json.loads(f.read(size))
    index = {}
    for key, info in header.items():
        if key == '__metadata__':
            continue
        if info['dtype'] != 'F32':
            raise ValueError(f'Expected FP32 weights for {key}')
        start, end = info['data_offsets']
        offset = 8 + size + start
        data = np.memmap(path, mode='r', dtype='<f4', shape=tuple(info['shape']), offset=offset)
        for transposed in range(2 if data.ndim == 2 else 1):
            a = data.T if transposed else data
            index[hashlib.sha256(a.tobytes()).digest()] = (offset, end - start, transposed)
    return index


def externalize(path, index, target):
    model = onnx.load(path)
    transforms = []
    for tensor in model.graph.initializer:
        match = index.get(hashlib.sha256(numpy_helper.to_array(tensor).tobytes()).digest())
        if not match:
            raise ValueError(f'Unmapped weight {tensor.name}: {tensor.dims}')
        offset, length, transposed = match
        if transposed:
            original = tensor.name
            tensor.name += '_source'
            tensor.dims[:] = tensor.dims[::-1]
            transforms.append(helper.make_node('Transpose', [tensor.name], [original], perm=[1, 0]))
        onnx.external_data_helper.set_external_data(tensor, CLIP_FILE, offset, length)
        tensor.data_location = onnx.TensorProto.EXTERNAL
        tensor.ClearField('raw_data')
    for node in reversed(transforms):
        model.graph.node.insert(0, node)
    data = model.SerializeToString()
    if len(data) > 2_000_000:
        raise ValueError('Unexpected embedded weights in graph')
    target.write_bytes(data)
    print(target.name, len(data), 'bytes')


@torch.no_grad()
def main():
    torch.backends.mha.set_fastpath_enabled(False)
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('weights', type=Path, nargs='?', default=find_weights())
    weights = parser.parse_args().weights
    if weights is None:
        parser.error('Run scripts/download_clip_model.py or pass the path to the safetensors file')
    index = weight_index(weights)
    model, _, _ = open_clip.create_model_and_transforms(
        'ViT-B-32-quickgelu', pretrained=str(weights), device='cpu', precision='fp32')
    model.eval()
    tokens = open_clip.get_tokenizer('ViT-B-32-quickgelu')(['a photo', 'a tree'])
    with tempfile.TemporaryDirectory() as tmp:
        for name, module, sample in [('visual', model.visual, torch.zeros(1, 3, 224, 224)),
                                     ('text', TextEncoder(model), tokens)]:
            path = Path(tmp) / f'{name}.onnx'
            torch.onnx.export(module.eval(), (sample,), str(path), dynamo=False, opset_version=17,
                              input_names=['input'], output_names=['features'],
                              dynamic_axes={'input': {0: 'batch'}, 'features': {0: 'batch'}})
            onnx.checker.check_model(str(path))
            externalize(path, index, ROOT / 'app/core/pose/models' / f'clip-{name}.onnx')


if __name__ == '__main__':
    main()
