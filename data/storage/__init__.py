"""
Storage package for evidence pack storage adapters.

This package contains implementations of the StorageAdapter interface
for various cloud storage providers.
"""
from data.storage.s3 import S3StorageAdapter

__all__ = ["S3StorageAdapter"]
