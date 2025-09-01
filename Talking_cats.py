import os
import sys
import time
import json
import logging
from io import BytesIO

import requests
from tqdm import tqdm


# Настройка логирования: пишем в файл и в консоль
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('cat_app.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)


def main():
    """
    Основная функция.
    Запрашивает токен и текст у пользователя, скачивает кота с текстом,
    сохраняет изображение и метаданные на Яндекс Диске с прогресс-баром,
    """
    # Запрашиваем токен
    token = input('Введите ваш OAuth-токен Яндекс.Диска: ').strip()
    if not token:
        print("Токен не может быть пустым")
        sys.exit(1)

    headers = {'Authorization': f'OAuth {token}'}

    # Проверяем, валиден ли токен
    logging.info("Проверка токена...")
    response = requests.get('https://cloud-api.yandex.net/v1/disk', headers=headers)
    if response.status_code != 200:
        logging.error(f"Неверный или недействительный токен: {response.status_code}")
        print("Ошибка: токен недействителен. Проверьте и попробуйте снова.")
        sys.exit(1)

    logging.info("Токен подтверждён.")

    # Запрашиваем у пользователя текст для картинки
    user_text = input('Введите фразу, которую скажет котик: ')
    logging.info(f"Получен текст: '{user_text}'")

    # URL для работы с Яндекс Диском
    disk_url = 'https://cloud-api.yandex.net/v1/disk/resources'
    folder_path = 'pd-fpy_134'

    # Создаём основную папку
    response = requests.put(
        disk_url,
        params={'path': folder_path},
        headers=headers
    )
    if response.status_code in (200, 201):
        logging.info("Папка pd-fpy_134 создана или уже существует")
    elif response.status_code == 409:
        logging.info("Папка pd-fpy_134 уже существует")
    else:
        logging.error(f"Ошибка при создании папки: {response.status_code} — {response.text}")
        sys.exit(1)

    # Создаём подпапку metadata для JSON-файлов
    metadata_path = f'{folder_path}/metadata'
    response = requests.put(
        disk_url,
        params={'path': metadata_path},
        headers=headers
    )
    if response.status_code in (200, 201):
        logging.info("Папка metadata создана или уже существует")
    elif response.status_code == 409:
        logging.info("Папка metadata уже существует")
    else:
        logging.error(f"Ошибка при создании metadata: {response.status_code} — {response.text}")
        sys.exit(1)

    # Формируем URL для получения изображения с текстом
    image_url = f'https://cataas.com/cat/says/{user_text}'
    response = requests.get(image_url, stream=True)
    if response.status_code != 200:
        logging.error(f"Не удалось загрузить изображение: {response.status_code}")
        sys.exit(1)

    # Получаем размер файла из заголовков
    total_size = int(response.headers.get('content-length', 0))
    buffer = bytearray()

    # Показываем прогресс-бар при скачивании
    with tqdm(
        desc="Скачивание кота",
        total=total_size,
        unit='B',
        unit_scale=True,
        ncols=80,
        colour='green'
    ) as pbar:
        for chunk in response.iter_content(chunk_size=1024):
            if chunk:
                buffer.extend(chunk)
                pbar.update(len(chunk))

    # Сохраняем содержимое как байты
    image_content = bytes(buffer)

    # Подготавливаем имя файла: убираем запрещённые символы
    filename = f"{user_text}.png"
    filename = ''.join(c for c in filename if c not in '<>:"/\\|?*')
    filename = filename or "cat"
    base_name, ext = os.path.splitext(filename)
    filename = f"{base_name}_{int(time.time())}{ext}"

    file_size = len(image_content)
    logging.info(f"Размер изображения: {file_size} байт")

    # Формируем метаданные
    info = {
        "filename": filename,
        "size_bytes": file_size
    }
    json_filename = f"info_{filename}.json"
    json_path = f"{metadata_path}/{json_filename}"

    # Получаем ссылку для загрузки JSON
    upload_link_url = 'https://cloud-api.yandex.net/v1/disk/resources/upload'
    params = {'path': json_path}
    response = requests.get(upload_link_url, headers=headers, params=params)
    if response.status_code != 200:
        logging.error(f"Ошибка получения ссылки для JSON: {response.text}")
        sys.exit(1)

    upload_url = response.json()['href']
    json_data = json.dumps(info, ensure_ascii=False, indent=4).encode('utf-8')
    requests.put(upload_url, data=json_data)
    logging.info(f"JSON-файл сохранён: {json_filename}")

    # Получаем ссылку для загрузки изображения
    params = {'path': f'{folder_path}/{filename}'}
    response = requests.get(upload_link_url, headers=headers, params=params)
    if response.status_code != 200:
        logging.error(f"Ошибка получения ссылки для изображения: {response.text}")
        sys.exit(1)

    upload_url = response.json()['href']

    # Обёртка для отслеживания прогресса при отправке
    class ProgressFileWrapper:
        """
        Обёртка над файловым объектом, чтобы отслеживать, сколько данных отправлено.
        Используется с tqdm для отображения прогресс-бара при загрузке на Яндекс Диск.
        """
        def __init__(self, file_obj, total_size, desc="Отправка на диск"):
            self.file_obj = file_obj
            self.total_size = total_size
            self.desc = desc
            self.pbar = tqdm(
                total=total_size,
                unit='B',
                unit_scale=True,
                ncols=80,
                colour='blue',
                desc=desc
            )

        def read(self, size=-1):
            """ Читает блок данных и обновляет прогресс-бар """
            data = self.file_obj.read(size)
            if data:
                self.pbar.update(len(data))
            return data

        def close(self):
            """ Закрывает прогресс-бар """
            self.pbar.close()


    # Подготавливаем данные для отправки
    file_data = BytesIO(image_content)
    wrapped_file = ProgressFileWrapper(file_data, file_size)

    # Отправляем изображение на Яндекс Диск с прогресс-баром
    try:
        result = requests.put(
            upload_url,
            files={'file': ('cat.png', wrapped_file, 'image/png')}
        )
        if result.status_code in (200, 201):
            logging.info(f"Изображение успешно сохранено: {filename}")
        else:
            logging.error(f"Ошибка загрузки: {result.status_code} — {result.text}")
            sys.exit(1)
    finally:
        wrapped_file.close()

    # Выводим имя файла - как результат работы
    print(filename)


# Запуск программы
if __name__ == '__main__':
    main()