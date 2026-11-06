import time
from pathlib import Path
from lmtrust.cache import CacheProvider
from lmtrust.analyze import CallableProvider

def slow_provider(sys_prompt, usr_prompt):
    print("  [СИМУЛЯЦИЯ] LLM думает... (2 секунды)")
    time.sleep(2)
    return '{"assumptions": [], "invariants": []}'

def run_demo():
    print("=== Фактическая проверка CacheProvider ===")
    
    # Очищаем кэш перед тестом
    cache_dir = Path(".lmtrust_demo_cache")
    inner = CallableProvider(slow_provider)
    cache = CacheProvider(inner, cache_dir=cache_dir)
    cache.clear()
    
    # ПЕРВЫЙ ВЫЗОВ (должен быть медленным)
    print("\n1. Первый вызов (Cold Cache):")
    start = time.time()
    resp1 = cache.complete("system", "test prompt")
    elapsed1 = time.time() - start
    print(f"  Время выполнения: {elapsed1:.2f} сек.")
    
    # ВТОРОЙ ВЫЗОВ (должен быть мгновенным)
    print("\n2. Второй вызов (Warm Cache):")
    start = time.time()
    resp2 = cache.complete("system", "test prompt")
    elapsed2 = time.time() - start
    print(f"  Время выполнения: {elapsed2:.4f} сек.")
    
    print(f"\nСтатистика кэша: {cache.stats}")
    
    # Убираем за собой
    cache.clear()
    if cache_dir.exists():
        cache_dir.rmdir()

if __name__ == "__main__":
    run_demo()
