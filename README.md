# Реестр библиотеки лекций

Источник меню и подключений для xore-stud. Приложение читает опубликованный каталог:
https://xore-stud.github.io/library-registry/version.json

## Первое включение

1. Сначала загрузить source.json и collections/ во все четыре lectures-* репозитория.
2. Затем загрузить файлы этого репозитория, включая .github/workflows/catalog.yml.
3. Settings → Actions: разрешить доверенный workflow. Settings → Pages → Source: GitHub Actions.
4. Actions → Publish catalog → Run workflow → дождаться успеха build и deploy.
5. Открыть адрес version.json выше и проверить, что это JSON, а не страница ошибки.

## Добавить лекцию

PDF загружается в нужный lectures-* репозиторий: collections/<набор>/lectures/lecture-0001.pdf.
Затем здесь вручную запустить Actions → Publish catalog → Run workflow.
Ни расписания, ни мгновенного межрепозиторного запуска пока нет.

## Источники и общие материалы

sources.json задаёт разрешённые публичные репозитории. Файлы directions/<направление>/direction.json
привязывают предмет к паре source_id и collection_id. Одинаковые названия не объединяют лекции.
Набор из common можно явно подключить нескольким предметам разных направлений.

Сборщик не исполняет код источников. Некорректные пути, PDF, номера или ссылки на отсутствующие
наборы прерывают публикацию. Предыдущий работающий Pages deployment сохраняется.
